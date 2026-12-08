import os, json, secrets, hashlib, time, re
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from argon2 import PasswordHasher
from core import *

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
ph=PasswordHasher()
ORIGIN=os.environ.get('SITE_ORIGIN','http://localhost:3000')
app.add_middleware(CORSMiddleware,allow_origins=[ORIGIN],allow_methods=['GET','POST','PATCH','DELETE','HEAD','OPTIONS'],allow_headers=['Authorization','Content-Type','Upload-Offset'],expose_headers=['Upload-Offset','Content-Disposition'])
@app.middleware('http')
async def privacy(request,call_next):
    try: response=await call_next(request)
    except ValueError as e: raise HTTPException(400,str(e))
    response.headers.update({'Cache-Control':'no-store','X-Robots-Tag':'noindex, nofollow, noarchive','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})
    return response
@app.exception_handler(ValueError)
async def bad_value(request,exc):
    from fastapi.responses import JSONResponse
    return JSONResponse({'detail':str(exc)},status_code=400)
def valid_session(c,token_hash):
    s=c.execute('select * from sessions where hash=? and expires>?',(token_hash,now())).fetchone()
    if not s: raise HTTPException(401,'Войдите снова')
    if s['role']=='preview':
        parent=c.execute("select session from tickets where kind='preview_session' and object=? and expires>?",(s['hash'],now())).fetchone()
        if not parent:raise HTTPException(401)
        valid_session(c,parent[0])
        if not c.execute('select 1 from galleries where id=?',(s['gallery'],)).fetchone():raise HTTPException(404)
    if s['role']=='client':
        g=c.execute('select * from galleries where id=?',(s['gallery'],)).fetchone()
        if not g or g['status']!='published' or g['version']!=s['version'] or (g['expires'] and g['expires']<=now()):
            raise HTTPException(404,'Галерея недоступна')
    return dict(s)
def auth(request:Request):
    header=request.headers.get('authorization','')
    if not header.startswith('Bearer '): raise HTTPException(401,'Требуется доступ')
    with db() as c: return valid_session(c,digest(header[7:]))
def owner(s=Depends(auth)):
    if s['role']!='owner': raise HTTPException(403,'Нет доступа')
    return s
def gallery_access(c,s,gid):
    g=c.execute('select * from galleries where id=?',(gid,)).fetchone()
    if not g or (s['role']!='owner' and s['gallery']!=gid): raise HTTPException(404,'Галерея недоступна')
    return g
def attempt_key(request,key):
    return key+':'+request.headers.get('x-real-ip',request.client.host if request.client else 'unknown')
def limited(c,request,key):
    ip=attempt_key(request,key)
    r=c.execute('select * from attempts where ip=?',(ip,)).fetchone()
    if r and r['until']>now() and r['count']>=10: raise HTTPException(429,'Слишком много попыток. Подождите 15 минут')
    count=r['count']+1 if r and r['until']>now() else 1
    c.execute('insert or replace into attempts values(?,?,?)',(ip,count,now()+900))
def session(c,role,g=None):
    token=secrets.token_urlsafe(32)
    c.execute('insert into sessions values(?,?,?,?,?)',(digest(token),role,g['id'] if g else None,g['version'] if g else 0,now()+43200))
    return {'token':token}
def gallery_fields(g): return {k:g[k] for k in ('id','title','description','date','status','expires','downloads','cover','focus_x','focus_y','cover_config','layout_config','language')}
def public_gallery(g):
    data=gallery_fields(g)
    layout=json.loads(data['layout_config'])
    data['layout_config']=json.dumps({k:layout[k] for k in ('style','mode','pins','order') if k in layout})
    return data
@app.get('/health')
def health(): return {'ok':True}
@app.get('/branding')
def branding():
    with db() as c:return dict(c.execute("select key,value from settings where key in ('title','signature')").fetchall())
@app.post('/login')
def login(body:dict,request:Request):
    with db(True) as c: limited(c,request,'owner')
    try: ph.verify(os.environ['OWNER_PASSWORD_HASH'],body.get('password',''))
    except Exception: raise HTTPException(401,'Неверный пароль')
    with db(True) as c:return session(c,'owner')
@app.post('/logout')
def logout(s=Depends(auth)):
    with db(True) as c:c.execute('delete from sessions where hash=?',(s['hash'],))
    return {'ok':True}
@app.post('/open')
def open_gallery(body:dict,request:Request):
    with db(True) as c:
        g=c.execute("select * from galleries where token_hash=? and status='published'",(digest(body.get('token','')),)).fetchone()
        if not g or (g['expires'] and g['expires']<=now()):
            limited(c,request,'invalid-gallery')
            error=HTTPException(404,'Галерея недоступна')
        elif g['password']:
            password=body.get('password')
            if not password:raise HTTPException(401,'Введите пароль галереи',headers={'X-Gallery-Language':g['language']})
            limited(c,request,'gallery-password:'+g['id'])
            try:ph.verify(g['password'],password)
            except Exception:error=HTTPException(401,'Введите пароль галереи',headers={'X-Gallery-Language':g['language']})
            else:
                # Undo the provisional attempt on success in this transaction.
                c.execute('delete from attempts where ip=?',(attempt_key(request,'gallery-password:'+g['id']),))
                return {**session(c,'client',g),'gallery':public_gallery(g)}
        else:return {**session(c,'client',g),'gallery':public_gallery(g)}
    # Commit the failed attempt before returning its HTTP error.
    raise error
@app.get('/admin/settings')
def settings(s=Depends(owner)):
    with db() as c:
        sid=os.environ.get('DEFAULT_STORE','local');cfg=c.execute('select * from stores where id=?',(sid,)).fetchone()
        used=c.execute('select coalesce(sum(size),0) from photos where store_id=?',(sid,)).fetchone()[0]
        return {**dict(c.execute("select key,value from settings where key in ('title','signature')").fetchall()),'store':sid,'quota':cfg['quota']*(100-cfg['reserve_percent'])//100,'capacity':cfg['quota'],'used':max(used,cfg['observed_used']),'reserved':c.execute('select coalesce(sum(u.size),0) from uploads u join galleries g on g.id=u.gallery where g.store_id=?',(sid,)).fetchone()[0],'free':shutil.disk_usage(ROOT).free,'disk_reserve':RESERVE,'local_limit':LOCAL_LIMIT,'local_used':local_usage()}
@app.patch('/admin/settings')
def set_settings(body:dict,s=Depends(owner)):
    if 'title' in body:
        if not isinstance(body['title'],str) or not body['title'].strip():raise ValueError('Укажите название сайта')
        body['title']=body['title'].strip()
    with db(True) as c:
        for k in ('title','signature'):
            if k in body:c.execute('insert or replace into settings values(?,?)',(k,str(body[k])[:200]))
    return {'ok':True}
@app.get('/admin/galleries')
def galleries(s=Depends(owner)):
    with db() as c:return [dict(g) for g in c.execute('select g.id,g.title,g.date,g.status,g.created,count(p.id) as count,coalesce(sum(p.size),0) as bytes from galleries g left join photos p on p.gallery=g.id group by g.id order by g.created desc')]
@app.post('/admin/galleries')
def create(body:dict,s=Depends(owner)):
    gid=uid();token=secrets.token_urlsafe(32)
    with db(True) as c:c.execute('insert into galleries(id,title,token_hash,token_enc,created,store_id) values(?,?,?,?,?,?)',(gid,str(body.get('title','Новая съёмка'))[:200],digest(token),FERNET.encrypt(token.encode()).decode(),now(),os.environ.get('DEFAULT_STORE','local')))
    with db(True) as c:c.execute('update galleries set layout_config=? where id=?',(json.dumps({'style':'mosaic','mode':'auto','ai_billing_version':2}),gid))
    return {'id':gid}
@app.get('/galleries/{gid}')
def get_gallery(gid:str,s=Depends(auth)):
    with db() as c:
        g=gallery_access(c,s,gid);data=gallery_fields(g) if s['role']=='owner' else public_gallery(g)
        data['cover_config']=json.loads(g['cover_config']);data['layout_config']=json.loads(g['layout_config'])
        if s['role']=='owner':
            from intelligence import billing
            amounts=billing(c,gid)
            data['layout_config'].update(ai_reserved=amounts['reserved'],ai_uncertain=amounts['uncertain'])
            data['ai_progress']={'total':c.execute("select count(*) from photos where gallery=? and state='ready'",(gid,)).fetchone()[0],
                'completed':c.execute("select count(*) from photos p join editorial a on a.photo=p.id where p.gallery=? and p.state='ready'",(gid,)).fetchone()[0]}
            for state,key in (('running','running'),('queued','queued'),('error','failed')):
                data['ai_progress'][key]=c.execute("select count(*) from jobs where gallery=? and kind='analyse' and state=?",(gid,state)).fetchone()[0]
        if s['role']=='owner':data.update({'token':FERNET.decrypt(g['token_enc'].encode()).decode(),'has_password':bool(g['password'])})
        data['photos']=[dict(p) for p in c.execute('select p.id,name,size,state,error,position,width,height,revision,f.capture,f.visual from photos p left join fingerprints f on f.photo=p.id where gallery=? order by position,id',(gid,)) if s['role']=='owner' or p['state']=='ready']
        results=dict(c.execute("""select p.id,coalesce(e.result,a.result) from photos p
            left join editorial e on e.photo=p.id left join analyses a on a.sha256=p.sha256
            where p.gallery=?""",(gid,)))
        for photo in data['photos']:
            result=results.get(photo['id'])
            if result:
                analysis=json.loads(result);photo['scene']=analysis.get('scene','');photo['tile_ratio']=analysis.get('tile_ratio');photo['importance']=analysis.get('importance',0);photo['auto_focus']={'x':analysis.get('focus_x',50),'y':analysis.get('focus_y',50)};photo['auto_subject_box']=analysis.get('subject_box')
                if analysis.get('subject_refs')==data['layout_config'].get('subject_refs') and 'subject_priority' in analysis:
                    photo['subject_priority']=analysis['subject_priority']
        if data['layout_config'].get('mode')!='manual':
            from sequence_mix import gallery_order
            data['layout_config']['mixed_order']=gallery_order(c,gid,data['photos'],data['layout_config'],ROOT,g['cover'])
        if s['role']!='owner':
            data['layout_config'].pop('shoot_note',None)
            data['layout_config'].pop('subject_refs',None)
            for photo in data['photos']:photo.pop('subject_priority',None)
            for photo in data['photos']:photo.pop('error',None)
        return data
@app.patch('/admin/galleries/{gid}')
def edit(gid:str,body:dict,s=Depends(owner)):
    allowed={'title','description','date','status','expires','downloads','cover','focus_x','focus_y','language'}
    if 'language' in body and body['language'] not in ('auto','ru','en'):raise ValueError('Invalid gallery language')
    with db(True) as c:
        gallery_access(c,s,gid)
        if 'status' in body and body['status'] not in ('draft','published','closed'):raise ValueError('Некорректный статус')
        if body.get('cover') and not c.execute('select 1 from photos where id=? and gallery=?',(body['cover'],gid)).fetchone():raise ValueError('Неверная обложка')
        for k in allowed&body.keys():c.execute(f'update galleries set {k}=? where id=?',(body[k],gid))
        if 'password' in body:c.execute('update galleries set password=?,version=version+1 where id=?',(ph.hash(body['password']) if body['password'] else None,gid))
        if 'status' in body:c.execute('update galleries set version=version+1 where id=?',(gid,))
        if 'order' in body:
            for pos,pid in enumerate(body['order']):c.execute('update photos set position=? where id=? and gallery=?',(pos,pid,gid))
    return {'ok':True}
@app.post('/admin/galleries/{gid}/rotate')
def rotate(gid:str,s=Depends(owner)):
    token=secrets.token_urlsafe(32)
    with db(True) as c:
        gallery_access(c,s,gid)
        c.execute('update galleries set token_hash=?,token_enc=?,version=version+1 where id=?',(digest(token),FERNET.encrypt(token.encode()).decode(),gid))
    return {'token':token}
@app.delete('/admin/galleries/{gid}')
def remove(gid:str,s=Depends(owner)):
    with db(True) as c:
        gallery_access(c,s,gid)
        # Worker serialization prevents a delete racing an original read/backup.
        c.execute("update galleries set status='closed',version=version+1 where id=?",(gid,))
        c.execute('insert into jobs(id,kind,gallery,created,payload) values(?,?,?,?,?)',(uid(),'delete',gid,now(),'{}'))
    return {'ok':True}
@app.post('/admin/galleries/{gid}/uploads')
def start_upload(gid:str,body:dict,s=Depends(owner)):
    size=int(body.get('size',0));sha=body.get('sha256','')
    if not 0<size<=100*1024**2 or not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('Некорректный размер или SHA-256')
    name=str(body.get('name','photo.jpg')).replace('\\','/').split('/')[-1][:200]
    with db(True) as c:
        g=gallery_access(c,s,gid)
        p=c.execute('select id,state from photos where gallery=? and sha256=?',(gid,sha)).fetchone()
        if p and p['state']=='ready':return {'duplicate':True,'id':p['id']}
        u=c.execute('select * from uploads where gallery=? and sha256=?',(gid,sha)).fetchone()
        if u:
            if u['offset']==u['size']:
                job=c.execute("select * from jobs where kind='ingest' and payload=? order by created desc limit 1",(json.dumps({'upload':u['id']}),)).fetchone()
                if job and job['state']=='error':c.execute("update jobs set state='queued',error=null where id=?",(job['id'],))
                else:return {'id':u['id'],'duplicate':True,'processing':True}
            return {'id':u['id'],'offset':u['offset']}
        admit(c,size,store_id=g['store_id']);identifier=uid()
        c.execute('insert into uploads(id,gallery,name,size,created,sha256) values(?,?,?,?,?,?)',(identifier,gid,name,size,now(),sha))
    return {'id':identifier,'offset':0}
@app.head('/admin/uploads/{identifier}')
def upload_head(identifier:str,s=Depends(owner)):
    from fastapi import Response
    with db() as c:u=c.execute('select * from uploads where id=?',(identifier,)).fetchone()
    if not u:raise HTTPException(404)
    return Response(headers={'Upload-Offset':str(u['offset'])})
@app.get('/admin/galleries/{gid}/uploads')
def upload_states(gid:str,s=Depends(owner)):
    with db() as c:
        gallery_access(c,s,gid);result=[]
        for u in c.execute('select * from uploads where gallery=?',(gid,)):
            j=c.execute("select state,error from jobs where kind='ingest' and payload=? order by created desc limit 1",(json.dumps({'upload':u['id']}),)).fetchone()
            result.append({'id':u['id'],'name':u['name'],'state':j['state'] if j else 'uploading','error':j['error'] if j else None,'offset':u['offset'],'size':u['size']})
        for entry in result:
            if c.execute('select 1 from comparisons where upload=? and decision is null',(entry['id'],)).fetchone():entry['state']='review'
        result.extend({'id':r[0],'state':r[1]} for r in c.execute('select upload,outcome from replacements where gallery=? and created>?',(gid,now()-86400)))
        return result
@app.patch('/admin/uploads/{identifier}')
async def chunk(identifier:str,request:Request,s=Depends(owner)):
    # Read bounded chunks before taking a short SQLite write lock.
    data=bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data)>4*1024**2:raise HTTPException(413,'Часть больше 4 МиБ')
    with db(True) as c:
        u=c.execute('select * from uploads where id=?',(identifier,)).fetchone()
        if not u:raise HTTPException(404)
        if int(request.headers.get('upload-offset','-1'))!=u['offset']:raise HTTPException(409,'Обновите смещение')
        if u['offset']+len(data)>u['size']:raise ValueError('Превышен размер файла')
        p=ROOT/'uploads'/identifier
        with p.open('r+b' if p.exists() else 'wb') as f:
            f.seek(u['offset']);f.write(data);f.truncate();f.flush();os.fsync(f.fileno())
        offset=u['offset']+len(data)
        c.execute('update uploads set offset=? where id=?',(offset,identifier))
        if offset==u['size']:
            c.execute('insert into jobs(id,kind,gallery,payload,created) values(?,?,?,?,?)',(uid(),'ingest',u['gallery'],json.dumps({'upload':identifier}),now()))
    return {'offset':offset,'uploaded':offset==u['size']}
@app.post('/tickets')
def ticket(body:dict,s=Depends(auth)):
    kind=body.get('kind');obj=body.get('id')
    with db(True) as c:
        if kind in ('preview','original'):
            p=c.execute('select * from photos where id=?',(obj,)).fetchone()
            if not p:raise HTTPException(404)
            g=gallery_access(c,s,p['gallery'])
        elif kind=='archive':
            j=c.execute("select * from jobs where id=? and kind in ('archive','archive_stream') and state='ready'",(obj,)).fetchone()
            if not j or j['session']!=s['hash']:raise HTTPException(404)
            g=gallery_access(c,s,j['gallery'])
        else:raise ValueError('Неверный тип')
        if kind!='preview' and s['role']!='owner' and not g['downloads']:raise HTTPException(403,'Скачивание отключено')
        token=secrets.token_urlsafe(32)
        c.execute('insert into tickets values(?,?,?,?,?)',(digest(token),s['hash'],kind,obj,now()+900))
    return {'url':f"{PUBLIC_API_ORIGIN}/files/{token}"}
@app.get('/files/{token}')
def file(token:str,request:Request):
    with db() as c:
        t=c.execute('select * from tickets where hash=? and expires>?',(digest(token),now())).fetchone()
        if not t or t['kind'] not in ('original','preview','archive'):raise HTTPException(404)
        s=valid_session(c,t['session'])
        if t['kind']=='archive':
            j=c.execute('select * from jobs where id=?',(t['object'],)).fetchone()
            if not j or j['state']!='ready':raise HTTPException(404)
            from zip_stream import legacy_response
            archive_job=dict(j);session_hash=t['session']
        else:archive_job=None
    if archive_job is not None:return legacy_response(archive_job,session_hash,request)
    with db() as c:
        # Revalidate after releasing the ticket lookup transaction.
        s=valid_session(c,t['session'])
        p=c.execute('select * from photos where id=?',(t['object'],)).fetchone()
        if not p or p['state']!='ready':raise HTTPException(404)
        g=gallery_access(c,s,p['gallery'])
        if t['kind']=='preview':
            if p['state']!='ready':raise HTTPException(404)
            return FileResponse(ROOT/'previews'/(p['revision'] or p['id']),media_type='image/jpeg')
        if s['role']!='owner' and not g['downloads']:raise HTTPException(403)
        from urllib.parse import quote
        def chunks():
            with (ROOT/'original-read.lock').open('a') as lock:
                if os.name!='nt':
                    import fcntl
                    fcntl.flock(lock,fcntl.LOCK_SH)
                with store(p['store_id']).read(p['object_key']) as f:
                    while data:=f.read(1024*1024):yield data
        return StreamingResponse(chunks(),media_type='application/octet-stream',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(p['name']),'Content-Length':str(p['size'])})
# Compatibility for already-open clients: metadata only; never queue a ZIP task.
@app.post('/galleries/{gid}/archives')
def archives(gid:str,body:dict,s=Depends(auth)):
    from zip_stream import authorize,selection
    with db() as c:
        g=gallery_access(c,s,gid);authorize(c,s['hash'],gid,g['version'])
        ids,_=selection(c,gid,body.get('ids',[]))
    return {'parts':[{'ids':ids,'number':1}]}
@app.post('/galleries/{gid}/archive-part')
def archive_part(gid:str,body:dict,s=Depends(auth)):
    from zip_stream import authorize,selection
    with db(True) as c:
        g=gallery_access(c,s,gid);authorize(c,s['hash'],gid,g['version'])
        ids,_=selection(c,gid,body.get('ids',[]));jid=uid()
        c.execute("insert into jobs(id,kind,gallery,session,payload,state,created,reserved) values(?,?,?,?,?,'ready',?,0)",(jid,'archive_stream',gid,s['hash'],json.dumps(ids),now()))
    return {'id':jid}
@app.get('/jobs/{jid}')
def job(jid:str,s=Depends(auth)):
    with db() as c:
        j=c.execute('select * from jobs where id=?',(jid,)).fetchone()
        if not j or j['session']!=s['hash']:raise HTTPException(404)
        gallery_access(c,s,j['gallery'])
        return {'state':j['state'],'error':j['error']}

from features import register
register(app)

from intelligence import register_ai
register_ai(app)

from zip_stream import register as register_zip
register_zip(app)

from exports import register_reviews
register_reviews(app)
