"""Gallery-local matching of exports. The worker serializes indexing and publishing."""
import hashlib
import json
import re
import shutil
from PIL import Image
from core import ROOT, admit, db, now, store, uid


def fingerprint(path):
    import pyvips
    with Image.open(path) as picture:
        exif=picture.getexif()
        tags=exif.get_ifd(34665)
        source=str(tags.get(42016,exif.get(42016,''))).lower()
        source=source if re.fullmatch('[0-9a-f]{32}',source) and len(set(source))>1 else None
        capture=str(tags.get(36867,exif.get(36867,''))) or None
    image=pyvips.Image.new_from_file(str(path),access='sequential').autorot()
    image=(image.icc_transform('srgb',embedded=True,depth=16) if image.get_typeof('icc-profile-data')
           else image.colourspace('srgb'))
    pixels=hashlib.sha256(f'{image.width}:{image.height}:{image.bands}:{image.format}:'.encode('ascii'))
    target=pyvips.TargetCustom()
    def consume(block):
        pixels.update(block)
        return len(block)
    target.on_write(consume)
    # Stream decoded raster samples directly, without a file encoder.
    image.rawsave_target(target)
    thumb=pyvips.Image.thumbnail(str(path),9,height=8,size='force',auto_rotate=True).colourspace('b-w')[0].cast('uchar')
    samples=bytes(thumb.write_to_memory())
    visual=sum((samples[y*9+x]>samples[y*9+x+1]) << (8*y+x) for y in range(8) for x in range(8))
    return "raw1:"+pixels.hexdigest(),format(visual,'016x'),source,capture


def match(rows,signature):
    pixels,visual,source,capture=signature
    # Different exports are comparable only with a real EXIF DateTimeOriginal.
    from datetime import datetime
    if not capture or not re.fullmatch(r"[0-9]{4}:[0-9]{2}:[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}",capture):
        return None,[]
    try:
        datetime.strptime(capture,"%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None,[]
    rows=[row for row in rows if row['capture']==capture]
    exact=[r for r in rows if r['pixels']==pixels]
    identified=[r for r in rows if source and capture and (r['source'],r['capture'])==(source,capture)]
    for matches in (exact,identified):
        if len(matches)==1:return matches[0]['photo'],[]
        if matches:return None,[r['photo'] for r in matches]
    ranked=sorted(((int(r['visual'],16)^int(visual,16)).bit_count(),r['photo']) for r in rows)
    return None,[pid for distance,pid in ranked if distance<=8][:8]


def index_one(photo):
    path=ROOT/'uploads'/'fingerprint-source'
    with db(True) as c:
        admit(c,photo['size'],'staging')
        c.execute("insert or replace into jobs(id,kind,state,reserved,created) values('index-reserve','index','running',?,?)",(photo['size'],now()))
    try:
        with store(photo['store_id']).read(photo['object_key']) as src,path.open('wb') as dst:
            remaining=photo['size']
            while remaining:
                block=src.read(min(1024*1024,remaining))
                if not block:raise ValueError('Неполный оригинал')
                dst.write(block)
                remaining-=len(block)
            if src.read(1):raise ValueError('Некорректный размер оригинала')
        with path.open('rb') as src:
            if hashlib.file_digest(src,'sha256').hexdigest()!=photo['sha256']:raise ValueError('Ошибка проверки оригинала')
        signature=fingerprint(path)
        with db(True) as c:
            c.execute('insert or replace into fingerprints select id,?,?,?,? from photos where id=? and sha256=?',(*signature,photo['id'],photo['sha256']))
    finally:
        path.unlink(missing_ok=True)
        with db(True) as c:c.execute("delete from jobs where id='index-reserve'")


def missing(c,gallery=None):
    return c.execute("""select p.* from photos p left join fingerprints f on f.photo=p.id
                        where (f.photo is null or f.pixels not like 'raw1:%') and p.state='ready' and (? is null or gallery=?) limit 1""",(gallery,gallery)).fetchone()


def retire_one():
    from zip_stream import Slot, HTTPException
    import fcntl
    with db() as c:
        old=c.execute('select * from retired_objects where created<? and preview not in (select id from uploads) limit 1',(now()-900,)).fetchone()
    if not old:return
    try:slot=Slot()
    except HTTPException:return
    try:
        with (ROOT/'original-read.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return
            store(old['store_id']).delete(old['object_key'])
            (ROOT/'previews'/old['preview']).unlink(missing_ok=True)
            for path in (ROOT/'renders').glob(old['preview']+'_*'):path.unlink(missing_ok=True)
            with db(True) as c:c.execute('delete from retired_objects where object_key=?',(old['object_key'],))
    finally:slot.close()
def register_reviews(app):
    from fastapi import Depends, HTTPException
    from fastapi.responses import FileResponse
    from app import owner
    @app.get('/admin/galleries/{gid}/comparisons')
    def reviews(gid:str,s=Depends(owner)):
        with db() as c:
            found=[]
            for row in c.execute("select u.id,u.name,r.candidates from comparisons r join uploads u on u.id=r.upload where gallery=? and decision is null",(gid,)):
                candidates=json.loads(row['candidates'])
                photos=[dict(p) for p in c.execute("select id,name,sha256 from photos where gallery=? and state='ready' and id in (select value from json_each(?))",(gid,json.dumps(candidates)))]
                found.append({'id':row['id'],'name':row['name'],'photos':photos})
            return found
    @app.get('/admin/galleries/{gid}/comparisons/{item}/preview')
    def preview(gid:str,item:str,s=Depends(owner)):
        with db() as c:
            if not c.execute('select 1 from comparisons r join uploads u on u.id=r.upload where u.gallery=? and u.id=?',(gid,item)).fetchone():raise HTTPException(404)
        return FileResponse(ROOT/'previews'/item,media_type='image/jpeg')
    @app.post('/admin/galleries/{gid}/comparisons/{item}')
    def decide(gid:str,item:str,body:dict,s=Depends(owner)):
        decision=body.get('decision')
        if decision not in ('skip','replace','add'):raise HTTPException(400)
        with db(True) as c:
            r=c.execute('select r.* from comparisons r join uploads u on u.id=r.upload where u.gallery=? and u.id=?',(gid,item)).fetchone()
            if not r or r['decision']:raise HTTPException(409,'Решение уже принято')
            target=body.get('target')
            if decision=='replace' and (target not in json.loads(r['candidates']) or not c.execute("select 1 from photos where gallery=? and id=? and sha256=? and state='ready'",(gid,target,body.get('sha256'))).fetchone()):raise HTTPException(409,'Кадр изменился. Обновите сравнение.')
            if decision=='skip':
                c.execute('insert into replacements values(?,?,?,?)',(item,gid,now(),'skipped'))
                c.execute('delete from uploads where id=?',(item,))
            else:
                c.execute('update comparisons set decision=?,target=?,target_sha=? where upload=?',(decision,target,body.get('sha256'),item))
                c.execute("insert into jobs(id,kind,gallery,payload,created) values(?,'ingest',?,?,?)",(uid(),gid,json.dumps({'upload':item}),now()))
        if decision=='skip':
            (ROOT/'uploads'/item).unlink(missing_ok=True)
            (ROOT/'previews'/item).unlink(missing_ok=True)
        return {'ok':True}
