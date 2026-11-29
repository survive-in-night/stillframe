"""Verified small original batches, preparation UI protocol and quota accounting."""
import io,json,hashlib,time,threading,zipfile
import pytest
from test_security import client,owner,gallery,photo,publish,core
from test_zip_stream import collect
import zip_stream as zs
import zip_staging as stage
import zip_prepare as prepare


@pytest.fixture(autouse=True)
def cleanup():
    with core.db(True) as c:c.execute('delete from attempts')
    yield
    with prepare._guard:
        active=prepare._active;prepare._active=None
    if active:active.close();active.response.pump.join(3)
    with core.db() as c:assert c.execute('select count(*) from zip_staging_reservations').fetchone()[0]==0
    assert not list(stage.CACHE.iterdir())


def remotes(monkeypatch,count=7,size=16384):
    g=gallery();items=[];payloads={}
    for i in range(count):
        pid,_=photo(g);data=(str(i).encode()+b'x'*size)
        with core.db(True) as c:
            c.execute("update photos set size=?,sha256=?,store_id='batch-test',position=? where id=?",(len(data),hashlib.sha256(data).hexdigest(),i,pid))
            p=dict(c.execute('select * from photos where id=?',(pid,)).fetchone())
        items.append(p);payloads[p['object_key']]=data
    class Remote:
        def read(self,key):return io.BytesIO(payloads[key])
    monkeypatch.setitem(core.STORES,'batch-test',Remote())
    return g,items,payloads


def wait_status(url,state):
    for _ in range(100):
        r=client.get(url,headers=owner);assert r.status_code==200,r.text
        value=r.json()
        if value['state']==state:return value
        if value['state']=='error':raise AssertionError(value)
        time.sleep(.02)
    raise AssertionError('Preparation timeout')


def start(g,auth=owner):
    r=client.post('/galleries/'+g+'/zip-download',json={'ids':[],'prepare':True},headers=auth)
    assert r.status_code==200,r.text
    return {k:v.removeprefix('/photo-api') if k.endswith('url') else v for k,v in r.json().items()}


def test_stages_three_before_first_zip_byte_and_releases_each_batch(monkeypatch):
    _,items,payloads=remotes(monkeypatch,size=4*1024**2)
    observed=[]
    def read(p):
        observed.append(p['id'])
        return io.BytesIO(payloads[p['object_key']])
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,read,stage=True)
    pump.start()
    try:
        assert pump.ready.wait(3)
        deadline=time.monotonic()+2
        while pump.output.qsize()<4 and time.monotonic()<deadline:time.sleep(.01)
        assert observed==[p['id'] for p in items[:3]]
        assert 1<=len(list(stage.CACHE.rglob('*.original')))<=3
        while pump.take() is not zs._END:pass
        pump.join()
        assert pump.error is None and pump.stager.max_files==3
        assert pump.stager.max_bytes<=stage.BATCH_BYTES
    finally:pump.abort();pump.join()


def test_batch_archive_integrity_order_and_zero_final_cache(monkeypatch):
    _,items,payloads=remotes(monkeypatch,count=11)
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,stage=True)
    result=collect(pump);assert pump.error is None
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        assert len(archive.infolist())==len(items)
        for info,p in zip(archive.infolist(),items):assert archive.read(info)==payloads[p['object_key']]
    assert pump.stager.max_files==3 and not list(stage.CACHE.iterdir())


def test_adaptive_batch_byte_cap(monkeypatch):
    _,items,_=remotes(monkeypatch,count=6,size=1000)
    monkeypatch.setattr(stage,'BATCH_BYTES',2200)
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,stage=True)
    collect(pump)
    assert pump.error is None and pump.stager.max_files==2 and pump.stager.max_bytes<=2200


def test_staging_reserve_blocks_parallel_writes(monkeypatch):
    _,items,_=remotes(monkeypatch,count=3,size=1024)
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,stage=True)
    batches=pump.stager;amount=sum(p['size'] for p in items)
    batches.reserve(amount)
    try:
        with core.db() as c:assert c.execute('select remaining from zip_staging_reservations').fetchone()[0]==amount
        monkeypatch.setattr(core,'local_usage',lambda:core.LOCAL_LIMIT-amount)
        with core.db(True) as c:
            with pytest.raises(ValueError,match='6 ГиБ'):core.admit(c,1,'staging')
    finally:batches.release_batch()


def test_insufficient_space_before_any_source_read(monkeypatch):
    _,items,_=remotes(monkeypatch,count=3)
    monkeypatch.setattr(core,'LOCAL_LIMIT',0)
    def read(p):raise AssertionError('No source should be opened')
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,read,stage=True)
    collect(pump);assert isinstance(pump.error,ValueError)


@pytest.mark.parametrize('fault',['hash','short','over','timeout'])
def test_failed_batch_leaves_no_copies_or_reservations(monkeypatch,fault):
    _,items,payloads=remotes(monkeypatch,count=3)
    def read(p):
        data=payloads[p['object_key']]
        if fault=='hash':data=b'z'*len(data)
        if fault=='short':data=data[:-1]
        if fault=='over':data+=b'z'
        if fault=='timeout':raise TimeoutError()
        return io.BytesIO(data)
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,read,stage=True)
    content=collect(pump)
    assert pump.error is not None and not pump.ready.is_set()
    assert b'PK\x05\x06' not in content


def test_retry_partial_source_preserves_reservation_and_checksum(monkeypatch):
    _,items,payloads=remotes(monkeypatch,count=1,size=2*1024**2)
    calls=0
    class Broken(io.BytesIO):
        def read(self,n):
            if self.tell():raise ConnectionResetError()
            return super().read(n)
    def read(p):
        nonlocal calls
        calls+=1
        return (Broken if calls==1 else io.BytesIO)(payloads[p['object_key']])
    pump=zs.ZipPump(lambda:iter(items),lambda _:None,read,stage=True)
    result=collect(pump)
    assert calls==2 and pump.error is None
    with zipfile.ZipFile(io.BytesIO(result)) as archive:assert archive.read(archive.namelist()[0])==next(iter(payloads.values()))


def test_cancel_during_preparation_aborts_ftps_and_allows_retry(monkeypatch):
    g,items,_=remotes(monkeypatch,count=3);entered=threading.Event();aborted=threading.Event()
    class Reader:
        def read(self,n):entered.set();aborted.wait(5);return b''
        def abort(self):aborted.set()
        def close(self):pass
    class Remote:
        def read(self,key):return Reader()
    monkeypatch.setitem(core.STORES,'batch-test',Remote())
    value=start(g);assert entered.wait(2)
    assert client.get(value['status_url'],headers=owner).json()['state']=='preparing'
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==429
    assert client.post(value['cancel_url'],json={},headers=owner).json()['cancelled']
    assert aborted.is_set() and client.get(value['status_url'],headers=owner).json()['state']=='cancelled'
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==200


def test_prepared_download_reuses_existing_producer_and_revalidates(monkeypatch):
    g,items,payloads=remotes(monkeypatch,count=5)
    value=start(g);wait_status(value['status_url'],'ready')
    active=prepare.get(value['url'].rsplit('/',1)[1]);original_thread=active.response.pump.thread
    r=client.get(value['url']);assert r.status_code==200
    assert active.response.pump.thread is original_thread
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        assert len(archive.infolist())==5
        for info,p in zip(archive.infolist(),items):assert archive.read(info)==payloads[p['object_key']]
    assert client.post(value['cancel_url'],json={},headers=owner).status_code==409


def test_preparation_reports_error_before_browser_download(monkeypatch):
    g,items,_=remotes(monkeypatch,count=1)
    class Remote:
        def read(self,key):raise PermissionError('private FTP server detail')
    monkeypatch.setitem(core.STORES,'batch-test',Remote())
    value=start(g)
    for _ in range(100):
        r=client.get(value['status_url'],headers=owner).json()
        if r['state']=='error':break
        time.sleep(.02)
    assert r['state']=='error' and 'private FTP' not in r['detail']
    assert client.get(value['url']).status_code==503
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==200


def test_revoke_while_prepared_and_foreign_status(monkeypatch):
    g,items,_=remotes(monkeypatch,count=3);auth=publish(g)
    value=start(g,auth)
    assert client.get(value['status_url'],headers=owner).status_code==404
    client.post('/admin/galleries/'+g+'/rotate',headers=owner)
    assert client.get(value['url']).status_code in (401,404)


def test_orphan_cleanup_only_touches_owned_cache():
    folder=stage.CACHE/core.uid();folder.mkdir();(folder/'0.part').write_bytes(b'incomplete')
    with core.db(True) as c:c.execute('insert into zip_staging_reservations values(?,?)',(folder.name,1000))
    original=core.ROOT/'originals'/'not-staging';original.write_bytes(b'preserve')
    try:
        slot=zs.Slot()
        try:stage.cleanup_orphans()
        finally:slot.close()
        assert original.read_bytes()==b'preserve'
    finally:original.unlink()


def test_first_preparation_does_not_read_a_second_batch(monkeypatch):
    g,items,payloads=remotes(monkeypatch,count=20,size=32);opens=[]
    class Remote:
        def read(self,key):opens.append(key);return io.BytesIO(payloads[key])
    monkeypatch.setitem(core.STORES,'batch-test',Remote())
    value=start(g);wait_status(value['status_url'],'ready');time.sleep(.15)
    assert opens==[p['object_key'] for p in items[:3]]
    result=client.get(value['url']);assert result.status_code==200
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:assert len(archive.infolist())==20


def test_cancel_after_ready_clears_files_and_slot(monkeypatch):
    g,_,_=remotes(monkeypatch,count=3,size=4*1024**2)
    value=start(g);wait_status(value['status_url'],'ready')
    assert list(stage.CACHE.rglob('*.original'))
    assert client.post(value['cancel_url'],json={},headers=owner).status_code==200
    assert client.get(value['url']).status_code==410
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==200


def test_abandoned_preparation_cleans_itself(monkeypatch):
    g,_,_=remotes(monkeypatch,count=3,size=4*1024**2)
    value=start(g);wait_status(value['status_url'],'ready')
    active=prepare.get(value['url'].rsplit('/',1)[1]);active.last_seen-=prepare.PREPARATION_IDLE+1
    deadline=time.monotonic()+3
    while not active.closed and time.monotonic()<deadline:time.sleep(.02)
    assert active.closed
    active.response.pump.join(2)
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==200
