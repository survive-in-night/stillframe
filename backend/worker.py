import json, time, hashlib, shutil, os
from core import *
from features import render,delete_photos
from intelligence import analyse,enqueue
from PIL import Image
Image.MAX_IMAGE_PIXELS=100_000_000

def ingest(j):
    identifier=json.loads(j['payload'])['upload']
    with db() as c:u=c.execute('select * from uploads where id=?',(identifier,)).fetchone()
    if not u:return
    path=ROOT/'uploads'/identifier
    with path.open('rb') as f:sha=hashlib.file_digest(f,'sha256').hexdigest()
    if sha!=u['sha256']:raise ValueError('Контрольная сумма не совпала')
    with Image.open(path) as image:
        if image.format not in ('JPEG','PNG') or image.width*image.height>100_000_000:raise ValueError('Неподдерживаемое изображение')
        image.verify()
    with db() as c:
        g=c.execute('select * from galleries where id=?',(u['gallery'],)).fetchone()
        existing=c.execute('select * from photos where gallery=? and sha256=?',(u['gallery'],sha)).fetchone()
    import pyvips
    from exports import fingerprint, match, missing, index_one
    if existing and existing['state']=='ready':
        with db(True) as c:c.execute('delete from uploads where id=?',(identifier,))
        path.unlink(missing_ok=True)
        return
    signature=fingerprint(path)
    while True:
        with db() as c:
            old=c.execute("""select p.* from photos p left join fingerprints f on f.photo=p.id
                where p.gallery=? and p.state='ready' and (f.photo is null or
                (f.pixels not like 'raw1:%' and f.visual=?)) limit 1""",(u['gallery'],signature[1])).fetchone()
        if not old:break
        index_one(old)
    with db() as c:
        rows=c.execute("select p.name,f.* from fingerprints f join photos p on p.id=f.photo where gallery=? and state='ready'",(u['gallery'],)).fetchall()
        review=c.execute('select * from comparisons where upload=?',(identifier,)).fetchone()
    # Export timestamps can change the file digest while leaving every pixel intact.
    if not (review and review['decision']) and any(r['pixels']==signature[0] for r in rows):
        with db(True) as c:
            c.execute("insert or replace into replacements(upload,gallery,created,outcome) values(?,?,?,'skipped')",(identifier,u['gallery'],now()))
            c.execute('delete from uploads where id=?',(identifier,))
        path.unlink(missing_ok=True)
        (ROOT/'previews'/identifier).unlink(missing_ok=True)
        return
    same_name=[r for r in rows if r['name'].casefold()==u['name'].casefold()]
    pid,candidates=match(same_name,signature)
    if len(candidates)==1:
        candidate=next(r for r in rows if r['photo']==candidates[0])
        same_export=(candidate['name'].casefold()==u['name'].casefold()
                     and candidate['capture']==signature[3] and candidate['visual']==signature[1]
                     and not (signature[2] and candidate['source'] and signature[2]!=candidate['source']))
        if same_export:
            pid,candidates=candidate['photo'],[]
    if review and review['decision']=='replace':
        with db() as c:live=c.execute("select sha256 from photos where id=? and gallery=? and state='ready'",(review['target'],u['gallery'])).fetchone()
        if not live or live[0]!=review['target_sha']:
            with db(True) as c:c.execute('update comparisons set decision=null,target=null,target_sha=null where upload=?',(identifier,))
            return
    if review and review['decision']:
        pid=review['target'] if review['decision']=='replace' else None
        candidates=[]
    image=pyvips.Image.thumbnail(str(path),1600,height=1600,size='down',auto_rotate=True).colourspace('srgb')
    data=image.jpegsave_buffer(Q=90,strip=True,optimize_coding=True)
    with db(True) as c:
        admit(c,len(data),'previews')
        (ROOT/'previews'/identifier).write_bytes(data)
        if candidates:
            c.execute('insert or replace into comparisons(upload,candidates) values(?,?)',(identifier,json.dumps(candidates)))
            return
    gid=u['gallery'];key=gid+'/'+identifier;sid=g['store_id']
    with db(True) as c:
        c.execute('insert or replace into retired_objects values(?,?,?,?,?)',(sid,key,u['size'],identifier,now()))
    with path.open('rb') as f:store(sid).write(key,f)
    with store(sid).read(key) as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=sha:raise ValueError('Ошибка сохранения оригинала')
    with db(True) as c:
        if pid:
            old=c.execute("select * from photos where id=? and gallery=? and state='ready'",(pid,gid)).fetchone()
            if not old:raise ValueError('Выбранный кадр больше недоступен')
            c.execute('insert or replace into retired_objects values(?,?,?,?,?)',(old['store_id'],old['object_key'],old['size'],old['revision'] or pid,now()))
            c.execute('update photos set revision=?,name=?,sha256=?,size=?,store_id=?,object_key=?,width=?,height=? where id=?',
                      (identifier,u['name'],sha,u['size'],sid,key,image.width,image.height,pid))
            previous=c.execute('select pixels from fingerprints where photo=?',(pid,)).fetchone()
            if previous and previous[0]==signature[0]:
                c.execute('insert or ignore into analyses select ?,result,model,created from analyses where sha256=?',(sha,old['sha256']))
            c.execute('insert into replacements(upload,gallery,created) values(?,?,?)',(identifier,gid,now()))
        elif existing:
            pid=existing['id']
            c.execute("update photos set revision=?,object_key=?,state='ready',error=null,width=?,height=? where id=?",(identifier,key,image.width,image.height,pid))
        else:
            pid=identifier
            position=c.execute('select coalesce(max(position),-1)+1 from photos where gallery=?',(gid,)).fetchone()[0]
            c.execute("insert into photos(id,gallery,name,size,sha256,store_id,object_key,position,state,width,height) values(?,?,?,?,?,?,?,?,'ready',?,?)",
                      (pid,gid,u['name'],u['size'],sha,sid,key,position,image.width,image.height))
        c.execute('insert or replace into fingerprints values(?,?,?,?,?)',(pid,*signature))
        c.execute('delete from retired_objects where object_key=?',(key,))
        c.execute('delete from uploads where id=?',(identifier,))
    path.unlink(missing_ok=True)
    with db(True) as c:
        cfg=json.loads(c.execute('select layout_config from galleries where id=?',(u['gallery'],)).fetchone()[0])
        if cfg.get('ai_enabled'):enqueue(c,u['gallery'])

def delete_gallery(j):
    with db() as c:photos=list(c.execute('select * from photos where gallery=?',(j['gallery'],)))
    for p in photos:
        store(p['store_id']).delete(p['object_key']);(ROOT/'previews'/(p['revision'] or p['id'])).unlink(missing_ok=True)
        for cached in (ROOT/'renders').glob((p['revision'] or p['id'])+'_*'):cached.unlink(missing_ok=True)
    with db(True) as c:
        for u in c.execute('select id from uploads where gallery=?',(j['gallery'],)):
            (ROOT/'uploads'/u['id']).unlink(missing_ok=True)
            (ROOT/'previews'/u['id']).unlink(missing_ok=True)
        c.execute('delete from uploads where gallery=?',(j['gallery'],))
        c.execute('delete from photos where gallery=?',(j['gallery'],))
        c.execute('delete from galleries where id=?',(j['gallery'],))

def cleanup():
    with db(True) as c:
        c.execute("update jobs set state='expired',reserved=0 where kind in ('archive','archive_stream') and created<? and state='ready' and not exists (select 1 from tickets where object=jobs.id and kind='archive' and expires>?)",(now()-3600,now()))
        c.execute('delete from replacements where created<?',(now()-86400,))
        c.execute('delete from zip_downloads where expires<?',(now(),))
        for u in c.execute('select id from uploads where created<? and id not in (select upload from comparisons)',(now()-7*86400,)):(ROOT/'uploads'/u['id']).unlink(missing_ok=True)
        c.execute('delete from uploads where created<? and id not in (select upload from comparisons)',(now()-7*86400,))
        c.execute('delete from tickets where expires<?',(now(),));c.execute('delete from sessions where expires<?',(now(),))
    if 'ftp' in STORES and now()-getattr(cleanup,'last_remote_scan',0)>3600:
        try:
            used=STORES['ftp'].account_usage()
            with db(True) as c:c.execute("update stores set observed_used=? where id='ftp'",(used,))
            cleanup.last_remote_scan=now()
        except Exception:
            cleanup.last_remote_scan=now()-3300
            print('Remote storage reconciliation deferred',flush=True)

def run_once():
    with db(True) as c:
        j=c.execute("select * from jobs where state='queued' order by case when kind='render' and json_extract(payload,'$.size')='full' then 0 when kind='delete_photos' then 0 when kind='render' then 1 when kind='analyse' then 3 else 2 end,created,rowid limit 1").fetchone()
        if not j:return False
        c.execute("update jobs set state='running' where id=?",(j['id'],))
    try:
        {'ingest':ingest,'delete':delete_gallery,'render':render,'delete_photos':delete_photos,'analyse':analyse}[j['kind']](j)
        with db(True) as c:c.execute("update jobs set state='ready',reserved=0 where id=? and state='running'",(j['id'],))
    except Exception as exc:
        message=str(exc)[:300]
        with db(True) as c:
            c.execute("update jobs set state='error',error=?,reserved=0 where id=?",(message,j['id']))
            if j['kind']=='delete_photos':
                for pid in json.loads(j['payload']):c.execute('update photos set error=? where id=?',(message,pid))
        print('Background task failed:',j['kind'],type(exc).__name__,flush=True)
    return True
if __name__=='__main__':
    with db(True) as c:
        c.execute("delete from jobs where id='index-reserve'")
        (ROOT/'uploads'/'fingerprint-source').unlink(missing_ok=True)
        c.execute("update jobs set state='error',error='Анализ прерван; автоматический повтор отключён' where state='running' and kind='analyse'")
        c.execute("update jobs set state='queued' where state='running'")
        c.execute("update jobs set reserved=0 where kind='render' and state='queued'")
    while True:
        cleanup()
        import fcntl
        with (ROOT/'maintenance.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            worked=run_once()
            if not worked and now()>=getattr(cleanup,'index_after',0):
                from exports import missing,index_one,retire_one
                try:
                    retire_one()
                    with db() as c:old=missing(c)
                    if old:index_one(old);worked=True
                except Exception as exc:
                    print('Index maintenance deferred:',type(exc).__name__,flush=True)
                    cleanup.index_after=now()+300
        if not worked:time.sleep(2)
