"""Owner editing and authorized, regenerable image renditions."""
from core import *

SIZES=('960','1600','3200','4096','full')
def render_path(pid,size):
    if size not in SIZES:raise ValueError('Неизвестный размер')
    return ROOT/'renders'/f'{pid}_{size}.jpg'

def request_render(c,p,size,retry=False):
    path=render_path(p['revision'] or p['id'],size)
    if path.exists():
        os.utime(path,None);return True
    payload=json.dumps({'photo':p['id'],'size':size},sort_keys=True)
    j=c.execute("select * from jobs where kind='render' and payload=? order by created desc,rowid desc limit 1",(payload,)).fetchone()
    if j and j['state'] in ('queued','running'):return False
    if j and j['state']=='error' and not retry:raise ValueError('Не удалось подготовить изображение. Повторите запрос позже')
    # Queued jobs hold no files. One heavy worker reserves its workspace at execution,
    # rather than reserving hundreds of mutually exclusive workspaces in advance.
    c.execute('insert into jobs(id,kind,gallery,payload,created,reserved) values(?,?,?,?,?,0)',(uid(),'render',p['gallery'],payload,now()))
    return False

def render(j):
    cfg=json.loads(j['payload']);size=cfg['size']
    with db(True) as c:
        p=c.execute("select * from photos where id=? and state='ready'",(cfg['photo'],)).fetchone()
        if not p:return
        c.execute('update jobs set reserved=0 where id=?',(j['id'],))
        needed=p['size']+(310*1024**2 if size=='full' else int(size)**2*3+2*1024**2)
        admit(c,needed,'render')
        c.execute('update jobs set reserved=? where id=?',(needed,j['id']))
    import pyvips
    path=render_path(p['revision'] or p['id'],size);temp=ROOT/'uploads'/('render-'+j['id'])
    output=path.with_suffix('.part')
    try:
        with store(p['store_id']).read(p['object_key']) as source,temp.open('wb') as target:shutil.copyfileobj(source,target,1024*1024)
        image=pyvips.Image.new_from_file(str(temp),access='random').autorot().colourspace('srgb') if size=='full' else pyvips.Image.thumbnail(str(temp),int(size),height=int(size),size='down',auto_rotate=True).colourspace('srgb')
        image.jpegsave(str(output),Q=95 if size=='full' else 90,strip=True,optimize_coding=True)
        if local_usage()>LOCAL_LIMIT or shutil.disk_usage(ROOT).free<RESERVE:raise ValueError('Недостаточно места для качественного изображения')
        with db() as c:live=c.execute("select 1 from photos where id=? and state='ready'",(p['id'],)).fetchone()
        if live:output.replace(path)
    finally:
        temp.unlink(missing_ok=True);output.unlink(missing_ok=True)

def delete_photos(j):
    for pid in json.loads(j['payload']):
        with db() as c:p=c.execute('select * from photos where id=? and gallery=?',(pid,j['gallery'])).fetchone()
        if not p:continue
        store(p['store_id']).delete(p['object_key'])
        (ROOT/'previews'/(p['revision'] or pid)).unlink(missing_ok=True)
        for path in (ROOT/'renders').glob((p['revision'] or pid)+'_*'):path.unlink(missing_ok=True)
        with db(True) as c:c.execute('delete from photos where id=?',(pid,))
    if 'ftp' in STORES:
        used=store('ftp').account_usage()
        with db(True) as c:c.execute("update stores set observed_used=? where id='ftp'",(used,))

def register(app):
    from app import owner,auth,gallery_access,valid_session,HTTPException,Depends,FERNET
    from fastapi.responses import FileResponse
    @app.post('/photos/{pid}/render')
    def image_request(pid:str,body:dict,s=Depends(auth)):
        size=str(body.get('size','3200'))
        with db(True) as c:
            p=c.execute("select * from photos where id=? and state='ready'",(pid,)).fetchone()
            if not p:raise HTTPException(404)
            gallery_access(c,s,p['gallery'])
            if not request_render(c,p,size,bool(body.get('retry'))):return {'state':'preparing'}
            token=secrets.token_urlsafe(32)
            c.execute('insert into tickets values(?,?,?,?,?)',(digest(token),s['hash'],'view_'+size,pid,now()+900))
            return {'state':'ready','url':PUBLIC_API_ORIGIN+'/view/'+token}
    @app.get('/view/{token}')
    def image_file(token:str):
        with db() as c:
            t=c.execute('select * from tickets where hash=? and expires>?',(digest(token),now())).fetchone()
            if not t or not t['kind'].startswith('view_'):raise HTTPException(404)
            s=valid_session(c,t['session']);p=c.execute("select * from photos where id=? and state='ready'",(t['object'],)).fetchone()
            if not p:raise HTTPException(404)
            gallery_access(c,s,p['gallery']);path=render_path(p['revision'] or p['id'],t['kind'][5:])
            if not path.exists():raise HTTPException(404,'Версия удалена из кеша')
            os.utime(path,None)
            return FileResponse(path,media_type='image/jpeg')
    @app.patch('/admin/galleries/{gid}/design')
    def design(gid:str,body:dict,s=Depends(owner)):
        with db(True) as c:
            g=gallery_access(c,s,gid)
            ids={r[0] for r in c.execute('select id from photos where gallery=?',(gid,))}
            for field in ('title','description','date'):
                if field in body:
                    if not isinstance(body[field],str) or len(body[field])>(10000 if field=='description' else 200):raise ValueError('Некорректный текст')
                    if field=='title' and not body[field].strip():raise ValueError('Укажите название галереи')
                    c.execute(f'update galleries set {field}=? where id=?',(body[field],gid))
            if 'cover' in body:
                if body['cover'] is not None and (not isinstance(body['cover'],str) or not c.execute("select 1 from photos where id=? and gallery=? and state='ready'",(body['cover'],gid)).fetchone()):raise HTTPException(404)
                c.execute('update galleries set cover=? where id=?',(body['cover'],gid))
            for field in ('cover_config','layout_config'):
                if field in body:
                    if not isinstance(body[field],dict) or len(json.dumps(body[field]))>200000:raise ValueError('Некорректные настройки')
                    value=body[field]
                    if field=='cover_config':
                        for target in ('desktop','mobile'):
                            if target not in value:continue
                            crop=value[target]
                            if not isinstance(crop,dict):raise ValueError('Некорректное кадрирование')
                            import math
                            for key,low,high in (('x',0,100),('y',0,100),('zoom',1,4)):
                                n=float(crop.get(key,50 if key!='zoom' else 1))
                                if not math.isfinite(n) or not low<=n<=high:raise ValueError('Кадрирование вне допустимого диапазона')
                    if field=='layout_config':
                        if value.get('mode','auto') not in ('auto','soft','manual'):raise ValueError('Некорректный режим')
                        pins=value.get('pins',{});order=value.get('order',[])
                        if not isinstance(pins,dict) or not isinstance(order,list):raise ValueError('Некорректная раскладка')
                        if not set(pins)<=ids or not all(isinstance(pid,str) for pid in order) or not set(order)<=ids or len(set(order))!=len(order):raise ValueError('Раскладка содержит неизвестные фотографии')
                        import math
                        for pin in pins.values():
                            if not isinstance(pin,dict) or pin.get('size','auto') not in ('auto','small','medium','large'):raise ValueError('Некорректный размер плитки')
                            if pin.get('shape','auto') not in ('auto','original','fixed'):raise ValueError('Некорректная форма плитки')
                            if pin.get('shape')=='fixed' or 'aspect_ratio' in pin:
                                ratio=pin.get('aspect_ratio')
                                if isinstance(ratio,bool) or not isinstance(ratio,(int,float)) or not math.isfinite(ratio) or not 1/3<=ratio<=3:raise ValueError('Некорректные пропорции плитки')
                            for key,low,high in (('x',0,100),('y',0,100),('zoom',1,4),('weight',1,4),('rank',0,10000)):
                                if key in pin:
                                    n=float(pin[key])
                                    if not math.isfinite(n) or not low<=n<=high:raise ValueError('Некорректное кадрирование плитки')
                        # Analysis budget, consent and spend belong to the analysis API.
                        current=json.loads(g['layout_config'])
                        value={**current,**{k:v for k,v in value.items() if k in ('mode','pins','order')},'style':'mosaic'}
                    c.execute(f'update galleries set {field}=? where id=?',(json.dumps(value),gid))
        return {'ok':True}
    @app.post('/admin/galleries/{gid}/photos/delete')
    def remove(gid:str,body:dict,s=Depends(owner)):
        ids=list(dict.fromkeys(body.get('ids',[])))
        if not ids or len(ids)>10000:raise ValueError('Выберите фотографии')
        with db(True) as c:
            g=gallery_access(c,s,gid)
            rows={r[0] for r in c.execute('select id from photos where gallery=?',(gid,))}
            if not set(ids)<=rows:raise HTTPException(404)
            for pid in ids:c.execute("update photos set state='deleting' where id=?",(pid,))
            layout=json.loads(g['layout_config'])
            layout['pins']={pid:pin for pid,pin in layout.get('pins',{}).items() if pid not in ids}
            layout['order']=[pid for pid in layout.get('order',[]) if pid not in ids]
            c.execute('update galleries set layout_config=? where id=?',(json.dumps(layout),gid))
            if g['cover'] in ids:
                remaining=c.execute("select id from photos where gallery=? and state='ready' order by position,id limit 1",(gid,)).fetchone()
                c.execute('update galleries set cover=? where id=?',(remaining[0] if remaining else None,gid))
            c.execute("update jobs set state='cancelled' where gallery=? and kind in ('archive','archive_stream') and state in ('ready','queued','running')",(gid,))
            c.execute('insert into jobs(id,kind,gallery,payload,created) values(?,?,?,?,?)',(uid(),'delete_photos',gid,json.dumps(ids),now()))
        return {'ok':True}
    @app.post('/admin/galleries/{gid}/preview-link')
    def preview(gid:str,s=Depends(owner)):
        with db(True) as c:
            g=gallery_access(c,s,gid);token=secrets.token_urlsafe(32)
            c.execute('insert into tickets values(?,?,?,?,?)',(digest(token),s['hash'],'owner_preview',gid,now()+900))
        return {'url':'/g#preview:'+token}
    @app.post('/open-preview')
    def open_preview(body:dict):
        with db(True) as c:
            t=c.execute("select * from tickets where hash=? and kind='owner_preview' and expires>?",(digest(body.get('token','')),now())).fetchone()
            if not t:raise HTTPException(404)
            parent=valid_session(c,t['session'])
            if parent['role']!='owner':raise HTTPException(403)
            token=secrets.token_urlsafe(32)
            c.execute('insert into sessions values(?,?,?,?,?)',(digest(token),'preview',t['object'],0,t['expires']))
            c.execute('insert into tickets values(?,?,?,?,?)',(uid(),t['session'],'preview_session',digest(token),t['expires']))
            return {'token':token,'gallery':{'id':t['object']}}
