import os,sys,tempfile,hashlib,io,zipfile
from pathlib import Path
from cryptography.fernet import Fernet
from argon2 import PasswordHasher
os.environ['DATA_DIR']=tempfile.mkdtemp()
os.environ['GALLERY_KEY']=Fernet.generate_key().decode()
os.environ['OWNER_PASSWORD_HASH']=PasswordHasher().hash('test-password')
os.environ['DISK_RESERVE_BYTES']='0'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from fastapi.testclient import TestClient
from app import app
import core
client=TestClient(app)
owner={'Authorization':'Bearer '+client.post('/login',json={'password':'test-password'}).json()['token']}
def gallery():return client.post('/admin/galleries',json={'title':'Тест'},headers=owner).json()['id']
def publish(g):
    client.patch('/admin/galleries/'+g,json={'status':'published'},headers=owner)
    token=client.get('/galleries/'+g,headers=owner).json()['token']
    return {'Authorization':'Bearer '+client.post('/open',json={'token':token}).json()['token']}
def photo(g,name='Кадр.jpg'):
    pid=core.uid();data=b'original-image-content-'+pid.encode();key=g+'/'+pid
    core.store('local').write(key,io.BytesIO(data))
    (core.ROOT/'previews'/pid).write_bytes(b'preview')
    with core.db(True) as c:c.execute("insert into photos(id,gallery,name,size,sha256,store_id,object_key,state,position) values(?,?,?,?,?,?,?,'ready',0)",(pid,g,name,len(data),hashlib.sha256(data).hexdigest(),'local',key))
    return pid,data
def test_no_listing_without_owner():
    assert client.get('/admin/galleries').status_code==401
    assert client.get('/admin/settings').status_code==401

def test_brand_name_cannot_be_blank():
    assert client.patch('/admin/settings',json={'title':'   ','signature':'oops'},headers=owner).status_code==400
    assert client.patch('/admin/settings',json={'title':'  Stillframe  ','signature':''},headers=owner).status_code==200
    assert client.get('/branding').json()=={'title':'Stillframe','signature':''}

def test_deleted_pins_do_not_block_later_editing():
    g=gallery();a,_=photo(g);b,_=photo(g)
    route='/admin/galleries/'+g+'/design'
    assert client.patch(route,json={'cover':a,'layout_config':{'mode':'manual','pins':{a:{'size':'large'}},'order':[a,b]}},headers=owner).status_code==200
    assert client.post('/admin/galleries/'+g+'/photos/delete',json={'ids':[a]},headers=owner).status_code==200
    updated=client.get('/galleries/'+g,headers=owner).json()
    assert updated['cover']==b and updated['layout_config']['pins']=={} and updated['layout_config']['order']==[b]
    assert client.patch(route,json={'title':'После удаления','layout_config':updated['layout_config']},headers=owner).status_code==200
    assert client.patch(route,json={'cover':a},headers=owner).status_code==404

def test_design_atomic_and_gallery_scoped():
    g,other=gallery(),gallery();pid,_=photo(g);foreign,_=photo(other)
    route='/admin/galleries/'+g+'/design'
    before=client.get('/galleries/'+g,headers=owner).json()
    assert client.patch(route,json={'title':'Changed','cover':foreign},headers=owner).status_code==404
    assert client.get('/galleries/'+g,headers=owner).json()['title']==before['title']
    assert client.patch(route,json={'title':'Changed','layout_config':{'pins':{foreign:{'size':'large'}}}},headers=owner).status_code==400
    assert client.get('/galleries/'+g,headers=owner).json()['title']==before['title']
    assert client.patch(route,json={'title':'Changed','cover_config':{'desktop':{'zoom':5}}},headers=owner).status_code==400
    with core.db(True) as c:c.execute('update galleries set layout_config=? where id=?',(__import__('json').dumps({'ai_spent':12,'ai_budget':30,'ai_enabled':False}),g))
    value={'title':'Live','description':'Draft','cover':pid,'cover_config':{'desktop':{'x':10,'y':80,'zoom':2}},'layout_config':{'mode':'soft','pins':{pid:{'size':'large','x':20,'y':30,'zoom':3}},'order':[pid],'ai_spent':0,'ai_enabled':True}}
    assert client.patch(route,json=value,headers=owner).status_code==200
    saved=client.get('/galleries/'+g,headers=owner).json()
    assert saved['title']=='Live' and saved['cover']==pid and saved['cover_config']==value['cover_config']
    assert saved['layout_config']['ai_spent']==12 and not saved['layout_config']['ai_enabled']
    assert saved['layout_config']['style']=='mosaic'
    auth=publish(g)
    assert client.patch(route,json={'title':'Client edit'},headers=auth).status_code==403
def test_cross_gallery_and_revocation():
    a,b=gallery(),gallery();pid,data=photo(a);pb,_=photo(b);auth=publish(a)
    assert client.get('/galleries/'+b,headers=auth).status_code==404
    assert client.post('/tickets',json={'kind':'original','id':pb},headers=auth).status_code==404
    url=client.post('/tickets',json={'kind':'original','id':pid},headers=auth).json()['url'].split('/photo-api')[1]
    assert client.get(url).content==data
    client.post('/admin/galleries/'+a+'/rotate',headers=owner)
    assert client.get(url).status_code in (401,404)
def test_download_permission_checked_again():
    g=gallery();pid,_=photo(g);auth=publish(g)
    url=client.post('/tickets',json={'kind':'original','id':pid},headers=auth).json()['url'].split('/photo-api')[1]
    client.patch('/admin/galleries/'+g,json={'downloads':0},headers=owner)
    assert client.get(url).status_code==403
def test_upload_resume_and_quota():
    g=gallery();data=b'a'*30;sha=hashlib.sha256(data).hexdigest();body={'name':'a.jpg','size':30,'sha256':sha}
    u=client.post('/admin/galleries/'+g+'/uploads',json=body,headers=owner).json()
    url='/admin/uploads/'+u['id']
    assert client.patch(url,content=data[:10],headers={**owner,'Upload-Offset':'0'}).json()['offset']==10
    assert client.patch(url,content=data[10:],headers={**owner,'Upload-Offset':'0'}).status_code==409
    assert client.post('/admin/galleries/'+g+'/uploads',json=body,headers=owner).json()['offset']==10
    assert client.head(url,headers=owner).headers['upload-offset']=='10'
    with core.db(True) as c:c.execute("update stores set quota=1 where id='local'")
    r=client.post('/admin/galleries/'+g+'/uploads',json={**body,'sha256':'b'*64},headers=owner)
    assert r.status_code==400
    with core.db(True) as c:c.execute("update stores set quota=? where id='local'",(9*core.GIB,))
def test_storage_path_traversal():
    import pytest
    with pytest.raises(ValueError):core.store('local').read('../gallery.sqlite')
def test_password_expiry_and_draft():
    g=gallery();token=client.get('/galleries/'+g,headers=owner).json()['token']
    assert client.post('/open',json={'token':token}).status_code==404
    client.patch('/admin/galleries/'+g,json={'status':'published','password':'secret'},headers=owner)
    assert client.post('/open',json={'token':token}).status_code==401
    assert client.post('/open',json={'token':token,'password':'secret'}).status_code==200
    client.patch('/admin/galleries/'+g,json={'expires':core.now()-1},headers=owner)
    assert client.post('/open',json={'token':token,'password':'secret'}).status_code==404
def test_disk_reserve(monkeypatch):
    import pytest
    class Disk:free=1
    monkeypatch.setattr(core.shutil,'disk_usage',lambda _:Disk())
    with core.db(True) as c:
        with pytest.raises(ValueError):core.admit(c,100)
def test_archive_names_and_checksums():
    g=gallery();a,data=photo(g);b,other=photo(g)
    url=client.post('/galleries/'+g+'/zip-download',json={'ids':[]},headers=owner).json()['url'].split('/photo-api')[1]
    response=client.get(url)
    assert response.status_code==200 and 'content-length' not in response.headers
    assert response.headers['x-accel-buffering']=='no'
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        assert set(z.namelist())=={'Кадр.jpg','Кадр (2).jpg'}
        assert {z.read(name) for name in z.namelist()}=={data,other}
        assert z.testzip() is None
    assert not list((core.ROOT/'archives').iterdir())

def test_external_quota_reserve_and_unknown_files():
    import pytest
    with core.db(True) as c:
        c.execute("insert or replace into stores(id,quota,reserve_percent,observed_used) values('external-test',1000,10,0)")
        core.admit(c,900,store_id='external-test')
        with pytest.raises(ValueError):core.admit(c,901,store_id='external-test')
        c.execute("update stores set observed_used=850 where id='external-test'")
        core.admit(c,50,store_id='external-test')
        with pytest.raises(ValueError):core.admit(c,51,store_id='external-test')
def test_store_quota_independent_of_local_cap(monkeypatch):
    monkeypatch.setattr(core,'LOCAL_LIMIT',20*core.GIB)
    import pytest
    class Disk:free=100*core.GIB
    monkeypatch.setattr(core.shutil,'disk_usage',lambda _:Disk())
    with core.db(True) as c:
        c.execute("insert or replace into stores(id,quota) values('quota-nine-test',?)",(9*core.GIB,))
        core.admit(c,9*core.GIB,store_id='quota-nine-test')
        with pytest.raises(ValueError):core.admit(c,9*core.GIB+1,store_id='quota-nine-test')


def test_global_local_limit_and_reservations(monkeypatch):
    import pytest
    class Disk: free=100*core.GIB
    monkeypatch.setattr(core.shutil,'disk_usage',lambda _:Disk())
    monkeypatch.setattr(core,'local_usage',lambda:6*core.GIB-100)
    with core.db(True) as c:
        pending=c.execute('select coalesce(sum(size-offset),0) from uploads').fetchone()[0]
        jobs=c.execute("select coalesce(sum(reserved),0) from jobs where state in ('queued','running')").fetchone()[0]
        remaining=100-pending-jobs
        core.admit(c,remaining,'staging')
        with pytest.raises(ValueError,match='6 ГиБ'):core.admit(c,remaining+1,'staging')

def test_six_gib_disk_reserve(monkeypatch):
    import pytest
    monkeypatch.setattr(core,'RESERVE',6*core.GIB)
    class Disk: free=6*core.GIB
    monkeypatch.setattr(core.shutil,'disk_usage',lambda _:Disk())
    with core.db(True) as c:
        with pytest.raises(ValueError,match='резерв 6 ГиБ'):core.admit(c,1,'staging')

def test_full_resolution_view_is_not_original_download():
    g=gallery();pid,_=photo(g);auth=publish(g)
    client.patch('/admin/galleries/'+g,json={'downloads':0},headers=owner)
    (core.ROOT/'renders'/f'{pid}_full.jpg').write_bytes(b'clean-full-view')
    assert client.post('/photos/'+pid+'/render',json={'size':'full'}).status_code==401
    response=client.post('/photos/'+pid+'/render',json={'size':'full'},headers=auth)
    assert response.status_code==200
    path=response.json()['url'].split('/photo-api')[1]
    assert client.get(path).content==b'clean-full-view'
    assert client.post('/tickets',json={'kind':'original','id':pid},headers=auth).status_code==403
    client.patch('/admin/galleries/'+g,json={'status':'closed'},headers=owner)
    assert client.get(path).status_code==404

def test_render_reservation_idempotent():
    g=gallery();pid,_=photo(g)
    for _ in range(2):assert client.post('/photos/'+pid+'/render',json={'size':'3200'},headers=owner).json()['state']=='preparing'
    with core.db() as c:assert c.execute("select count(*) from jobs where kind='render' and gallery=?",(g,)).fetchone()[0]==1
    assert client.post('/photos/'+pid+'/render',json={'size':'9999'},headers=owner).status_code==400

def test_delete_blocks_old_tickets_and_releases_original():
    from features import delete_photos
    g=gallery();pid,_=photo(g);other,_=photo(g);auth=publish(g)
    path=client.post('/tickets',json={'kind':'original','id':pid},headers=auth).json()['url'].split('/photo-api')[1]
    client.patch('/admin/galleries/'+g,json={'cover':pid},headers=owner)
    assert client.post('/admin/galleries/'+g+'/photos/delete',json={'ids':[pid]},headers=auth).status_code==403
    assert client.post('/admin/galleries/'+g+'/photos/delete',json={'ids':[pid]},headers=owner).status_code==200
    assert client.get(path).status_code==404
    assert client.get('/galleries/'+g,headers=owner).json()['cover']==other
    delete_photos({'gallery':g,'payload':__import__('json').dumps([pid])})
    assert not core.store('local').exists(g+'/'+pid)

def test_preview_link_scoped_and_revoked_with_owner_session():
    g=gallery();other=gallery()
    with core.db(True) as c:
        from app import session
        owner_token=session(c,'owner')['token']
    headers={'Authorization':'Bearer '+owner_token}
    link=client.post('/admin/galleries/'+g+'/preview-link',headers=headers).json()['url']
    opened=client.post('/open-preview',json={'token':link.split('preview:')[1]})
    access={'Authorization':'Bearer '+opened.json()['token']}
    assert client.get('/galleries/'+g,headers=access).status_code==200
    assert client.get('/galleries/'+other,headers=access).status_code==404
    assert client.patch('/admin/galleries/'+g,json={'title':'denied'},headers=access).status_code==403
    client.post('/logout',headers=headers)
    assert client.get('/galleries/'+g,headers=access).status_code==401

def test_cover_configuration_roundtrip():
    g=gallery();config={'desktop':{'x':30,'y':80,'zoom':2},'mobile':{'x':65,'y':20,'zoom':1.5}}
    assert client.patch('/admin/galleries/'+g+'/design',json={'cover_config':config},headers=owner).status_code==200
    assert client.get('/galleries/'+g,headers=owner).json()['cover_config']==config

def test_duplicate_bytes_ignore_name_and_different_bytes_keep_name():
    g=gallery();pid,data=photo(g,name='same.jpg');sha=hashlib.sha256(data).hexdigest()
    with core.db(True) as c:c.execute('update photos set sha256=? where id=?',(sha,pid))
    assert client.post('/admin/galleries/'+g+'/uploads',headers=owner,json={'name':'renamed.jpg','size':len(data),'sha256':sha}).json()['duplicate']
    result=client.post('/admin/galleries/'+g+'/uploads',headers=owner,json={'name':'same.jpg','size':len(data),'sha256':'f'*64}).json()
    assert not result.get('duplicate') and result.get('id')!=pid

def test_ai_disabled_never_enqueues_requests():
    g=gallery();photo(g)
    cfg=client.get('/admin/ai',headers=owner).json()
    assert cfg['paid_enabled'] is False
    assert client.post('/admin/galleries/'+g+'/analyse',json={'enabled':True,'budget':10},headers=owner).status_code==400
    assert client.post('/admin/galleries/'+g+'/analyse',json={'enabled':False},headers=owner).status_code==200
    with core.db() as c:assert c.execute("select count(*) from jobs where kind='analyse'",()).fetchone()[0]==0


import pytest
@pytest.fixture
def ai_case(monkeypatch):
    import intelligence as ai
    gid=gallery();pid,_=photo(gid)
    with core.db(True) as c:
        previous=c.execute("select value from settings where key='ai_config'").fetchone()[0]
        cfg={'model':'sample-vision','input_rate':260,'output_rate':1300,'cache_rate':13,'paid_enabled':True,'key':core.FERNET.encrypt(b'test-key').decode()}
        c.execute("update settings set value=? where key='ai_config'",(__import__('json').dumps(cfg),))
        c.execute('update galleries set layout_config=? where id=?',(__import__('json').dumps({'ai_enabled':True,'ai_budget':20,'ai_spent':0,'ai_billing_version':2}),gid))
    monkeypatch.setattr(ai,'image_data',lambda _:b'synthetic-jpeg')
    job={'id':core.uid(),'gallery':gid,'payload':__import__('json').dumps({'photo':pid})}
    yield ai,job,cfg
    with core.db(True) as c:c.execute("update settings set value=? where key='ai_config'",(previous,))

def test_ai_usage_counts_cache_and_reasoning_once():
    import intelligence as ai
    usage={'prompt_tokens':1000,'completion_tokens':100,'prompt_tokens_details':{'cached_tokens':200},'completion_tokens_details':{'reasoning_tokens':50}}
    assert ai.usage_amount(usage,{'input_rate':260,'output_rate':1300,'cache_rate':13})==340600
    with pytest.raises(ValueError):ai.usage_amount({},{'input_rate':260,'output_rate':1300,'cache_rate':13})

def test_model_bills_usage_releases_reserve_and_preserves_after_restart(ai_case,monkeypatch):
    ai,job,cfg=ai_case
    import httpx,json
    def response(url,**kwargs):
        assert kwargs['json']['model']=='sample-vision'
        with core.db() as c:
            assert ai.billing(c,job['gallery'])['reserved']==3.9
            assert json.loads(c.execute('select layout_config from galleries where id=?',(job['gallery'],)).fetchone()[0])['ai_spent']==0
        return httpx.Response(200,headers={'X-Request-ID':'test-request'},json={'usage':{'prompt_tokens':1000,'completion_tokens':100},'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'importance':.7,'focus_x':40,'focus_y':60,'scene':'Two people'})}}]})
    monkeypatch.setattr(ai.httpx,'post',response)
    ai.analyse(job);ai.analyse(job);ai.initialize()
    with core.db() as c:
        row=c.execute('select * from ai_requests where id=?',(job['id'],)).fetchone()
        assert row['state']=='actual' and row['amount']==390000 and row['reserve']==0
        layout=json.loads(c.execute('select layout_config from galleries where id=?',(job['gallery'],)).fetchone()[0])
        assert layout['ai_spent']==.39 and not layout.get('ai_legacy_estimate')

def test_ai_timeout_keeps_uncertain_and_never_retries(ai_case,monkeypatch):
    ai,job,_=ai_case
    def timeout(*a,**kw):raise ai.httpx.ReadTimeout('timeout')
    monkeypatch.setattr(ai.httpx,'post',timeout)
    with pytest.raises(ai.httpx.ReadTimeout):ai.analyse(job)
    with pytest.raises(ValueError,match='уже отправлялся'):ai.analyse(job)
    with core.db() as c:
        assert ai.billing(c,job['gallery'])=={'reserved':0,'uncertain':3.9}
        assert c.execute('select amount from ai_requests where id=?',(job['id'],)).fetchone()[0] is None

def test_ai_rejected_request_releases_budget(ai_case,monkeypatch):
    ai,job,_=ai_case
    monkeypatch.setattr(ai.httpx,'post',lambda *a,**kw:ai.httpx.Response(402))
    with pytest.raises(ValueError):ai.analyse(job)
    with core.db() as c:
        assert ai.billing(c,job['gallery'])=={'reserved':0,'uncertain':0}
        assert c.execute('select amount from ai_requests where id=?',(job['id'],)).fetchone()[0]==0

def test_ai_unusable_answer_still_bills_tokens(ai_case,monkeypatch):
    ai,job,_=ai_case
    monkeypatch.setattr(ai.httpx,'post',lambda *a,**kw:ai.httpx.Response(200,json={'usage':{'prompt_tokens':1000,'completion_tokens':100},'choices':[{'finish_reason':'length'}]}))
    with pytest.raises(ValueError):ai.analyse(job)
    with core.db() as c:
        assert c.execute('select amount from ai_requests where id=?',(job['id'],)).fetchone()[0]==390000
        assert ai.billing(c,job['gallery'])=={'reserved':0,'uncertain':0}

def test_ai_only_unsubmitted_budget_failures_requeue(ai_case):
    ai,job,_=ai_case
    with core.db(True) as c:
        c.execute("insert into jobs(id,kind,gallery,payload,state,error,created) values(?,'analyse',?,?,'error','Достигнут лимит ИИ на галерею',?)",(job['id'],job['gallery'],job['payload'],core.now()))
        ai.enqueue(c,job['gallery'])
        assert c.execute('select state from jobs where id=?',(job['id'],)).fetchone()[0]=='queued'
        c.execute("update jobs set state='error',error='timeout' where id=?",(job['id'],))
        ai.enqueue(c,job['gallery'])
        assert c.execute('select state from jobs where id=?',(job['id'],)).fetchone()[0]=='error'


def test_queued_renders_do_not_reserve_parallel_workspaces(monkeypatch):
    import features,json
    gid=gallery();pid,_=photo(gid)
    with core.db() as c:p=dict(c.execute('select * from photos where id=?',(pid,)).fetchone())
    def deny_work(c,amount,*args,**kwargs):
        if amount:raise ValueError('disk reserve')
    monkeypatch.setattr(features,'admit',deny_work)
    with core.db(True) as c:
        for size in features.SIZES:assert not features.request_render(c,p,size)
        jobs=c.execute("select * from jobs where gallery=? and kind='render'",(gid,)).fetchall()
        assert len(jobs)==5 and sum(j['reserved'] for j in jobs)==0
    full=next(dict(j) for j in jobs if json.loads(j['payload'])['size']=='full')
    with pytest.raises(ValueError,match='disk reserve'):features.render(full)
    with core.db() as c:assert c.execute('select reserved from jobs where id=?',(full['id'],)).fetchone()[0]==0


def test_tile_shapes_validate_and_save_atomically():
    gid=gallery();pid,_=photo(gid);route='/admin/galleries/'+gid+'/design'
    value={'title':'Форма','layout_config':{'mode':'auto','pins':{pid:{'shape':'fixed','aspect_ratio':2/3,'x':23,'y':81,'zoom':2}}}}
    assert client.patch(route,json=value,headers=owner).status_code==200
    assert client.get('/galleries/'+gid,headers=owner).json()['layout_config']['pins'][pid]==value['layout_config']['pins'][pid]
    for bad in ({'shape':'bad'},{'shape':'fixed'},{'shape':'fixed','aspect_ratio':0},{'shape':'fixed','aspect_ratio':4},{'shape':'fixed','aspect_ratio':'1'},{'shape':'fixed','aspect_ratio':True}):
        assert client.patch(route,json={'title':'Wrong','layout_config':{'pins':{pid:bad}}},headers=owner).status_code==400
        assert client.get('/galleries/'+gid,headers=owner).json()['title']=='Форма'
    assert client.patch(route,json={'layout_config':{'pins':{pid:{'shape':'original'}}}},headers=owner).status_code==200

def test_registered_admin_routes_require_owner():
    from app import owner as guard
    from fastapi.routing import APIRoute
    import re
    gid=gallery()
    guest=publish(gid)
    link=client.post(f'/admin/galleries/{gid}/preview-link',headers=owner).json()['url'].split(':')[-1]
    preview={'Authorization':'Bearer '+client.post('/open-preview',json={'token':link}).json()['token']}
    for route in app.routes:
        if not isinstance(route,APIRoute) or not route.path.startswith('/admin/'):continue
        assert any(d.call is guard for d in route.dependant.dependencies),route.path
        path=re.sub(r'\{[^}]+\}',gid,route.path)
        for method in route.methods:
            for headers,expected in (({},401),(guest,403),(preview,403)):
                assert client.request(method,path,headers=headers,json={}).status_code==expected,(route.path,method)


def test_exports_replace_pixels_and_review_edits():
    import pytest
    pytest.importorskip('pyvips')
    import worker,json
    from PIL import Image
    gid=gallery()
    def upload(value,comment):
        image=Image.new('RGB',(64,48),(value,44,90));out=io.BytesIO()
        exif=Image.Exif();exif[270]=comment
        image.save(out,'JPEG',exif=exif);data=out.getvalue()
        info=client.post(f'/admin/galleries/{gid}/uploads',headers=owner,json={'name':'export.jpg','size':len(data),'sha256':hashlib.sha256(data).hexdigest()}).json()
        if info.get('duplicate'):return info['id']
        item=info['id']
        assert client.patch('/admin/uploads/'+item,headers={**owner,'Upload-Offset':'0'},content=data).is_success
        worker.ingest({'payload':json.dumps({'upload':item})})
        return item
    first=upload(20,'A');assert upload(20,'A')==first
    second=upload(20,'B')
    def photos():return client.get(f'/galleries/{gid}',headers=owner).json()['photos']
    assert [(p['id'],p['revision']) for p in photos()]==[(first,second)]
    third=upload(60,'C')
    route=f'/admin/galleries/{gid}/comparisons'
    review=client.get(route,headers=owner).json()[0]
    assert review['id']==third and review['photos'][0]['id']==first
    assert len(photos())==1
    assert client.post(route+'/'+third,headers=owner,json={'decision':'replace','target':first,'sha256':review['photos'][0]['sha256']}).is_success
    worker.ingest({'payload':json.dumps({'upload':third})})
    assert [(p['id'],p['revision']) for p in photos()]==[(first,third)]

def test_failed_replacement_keeps_published_bytes(monkeypatch):
    import pytest,json
    pytest.importorskip('pyvips')
    import worker
    from PIL import Image
    from exports import fingerprint
    gid=gallery();pid,old_bytes=photo(gid)
    path=core.ROOT/'uploads'/core.uid()
    Image.new('RGB',(80,40),'blue').save(path,'PNG')
    raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    job={'payload':json.dumps({'upload':path.name})}
    with core.db(True) as c:
        c.execute('insert into fingerprints values(?,?,?,?,?)',(pid,*fingerprint(path)))
        c.execute('insert into uploads values(?,?,?,?,?,?,?)',(path.name,gid,'Новая.png',len(raw),len(raw),core.now(),sha))
    storage=core.store('local');normal=storage.read
    with monkeypatch.context() as m:
        m.setattr(storage,'read',lambda key:io.BytesIO(b'broken') if key.endswith(path.name) else normal(key))
        with pytest.raises(ValueError,match='Ошибка сохранения'):worker.ingest(job)
    with core.db() as c:
        old=c.execute('select * from photos where gallery=?',(gid,)).fetchone()
        assert old['id']==pid and old['revision'] is None
        with normal(old['object_key']) as f:assert f.read()==old_bytes
    with monkeypatch.context() as m:
        m.setattr(core,'RESERVE',2**60)
        with pytest.raises(ValueError,match='места'):worker.ingest(job)
    worker.ingest(job)
    worker.ingest(job)
    with core.db() as c:
        assert c.execute('select id,revision from photos where gallery=?',(gid,)).fetchall()[0][:]==(pid,path.name)


def test_open_exposes_only_public_layout():
    import json
    gid=gallery()
    with core.db(True) as c:c.execute("update galleries set status='published',layout_config=? where id=?",(json.dumps({'mode':'auto','ai_budget':100,'ai_spent':8}),gid))
    token=client.get('/galleries/'+gid,headers=owner).json()['token']
    isolated=TestClient(app,client=('public-layout-test',50000))
    response=isolated.post('/open',json={'token':token})
    assert response.is_success
    layout=response.json()['gallery']['layout_config']
    assert json.loads(layout)=={'mode':'auto'}

def test_concurrent_duplicate_upload_creates_one_slot():
    from concurrent.futures import ThreadPoolExecutor
    gid=gallery()
    data={'name':'export.jpg','sha256':hashlib.sha256(b'concurrent').hexdigest(),'size':10}
    def start(_):
        response=client.post(f'/admin/galleries/{gid}/uploads',json=data,headers=owner)
        assert response.is_success
        return response.json()['id']
    with ThreadPoolExecutor(2) as pool:assert len(set(pool.map(start,range(2))))==1


def test_source_identity_requires_unique_capture_and_gallery_candidates():
    from exports import match
    row={'photo':'first','pixels':'old','visual':'ffffffffffffffff','source':'camera-id','capture':'capture-time'}
    sig=('new','0000000000000000','camera-id','capture-time')
    assert match([row],sig)==('first',[])
    assert match([row],(*sig[:3],'other-time'))==(None,[])
    assert match([row,{**row,'photo':'second'}],sig)==(None,['first','second'])

def test_valid_gallery_opens_after_legacy_limit_and_repeated_refresh():
    gid=gallery()
    publish(gid)
    token=client.get('/galleries/'+gid,headers=owner).json()['token']
    with core.db(True) as c:c.execute('insert or replace into attempts values(?,?,?)',('gallery:testclient',10,core.now()+900))
    for _ in range(14):
        assert client.post('/open',json={'token':token}).is_success

@pytest.mark.parametrize('provider',['OpenAI','Anthropic','Gemini','OpenRouter','Custom'])
def test_provider_image_request(ai_case,monkeypatch,provider):
    import json,httpx
    ai,job,_=ai_case
    base=ai.PROVIDERS[provider] or 'https://vision.example.test/v1'
    with core.db(True) as c:
        cfg=ai.configuration(c)
        cfg.update(provider=provider,endpoint=base)
        c.execute("update settings set value=? where key='ai_config'",(json.dumps(cfg),))
    def send(url,headers,json,timeout):
        assert url.startswith(base+'/') and json['model']=='sample-vision'
        if provider=='Anthropic':
            assert headers['x-api-key']=='test-key'
            body={'stop_reason':'end_turn','usage':{'input_tokens':12,'output_tokens':4},'content':[{'type':'text','text':'{"importance":0.5}'}]}
        else:
            assert headers['Authorization']=='Bearer test-key'
            body={'usage':{'prompt_tokens':12,'completion_tokens':4},'choices':[{'finish_reason':'stop','message':{'content':'{"importance":0.5}'}}]}
        return httpx.Response(200,json=body)
    monkeypatch.setattr(ai.httpx,'post',send)
    ai.analyse(job)
    with core.db() as c:assert c.execute('select state from ai_requests where id=?',(job['id'],)).fetchone()[0]=='actual'

def test_gallery_language_is_owner_controlled():
    gid=gallery();route='/admin/galleries/'+gid
    assert client.get('/galleries/'+gid,headers=owner).json()['language']=='auto'
    for language in ('ru','en','auto'):
        assert client.patch(route,headers=owner,json={'language':language}).is_success
        assert client.get('/galleries/'+gid,headers=owner).json()['language']==language
    assert client.patch(route,headers=owner,json={'language':'unknown'}).status_code==400
    assert client.patch(route,json={'language':'en'}).status_code==401
