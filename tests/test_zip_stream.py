"""Streaming downloads: security, integrity, cancellation and bounded buffering."""
import asyncio,hashlib,io,json,socket,threading,time,zipfile
import anyio,pytest
from starlette.requests import Request
from test_security import client,owner,gallery,photo,publish,core
import zip_stream as zs
from ftp_storage import RemoteReader


@pytest.fixture(autouse=True)
def independent_rate_limit():
    with core.db(True) as con:con.execute('delete from attempts')


def ticket(g,ids=None,auth=None):
    r=client.post('/galleries/'+g+'/zip-download',json={'ids':ids or []},headers=auth or owner)
    assert r.status_code==200,r.text
    return r.json()['url'].split('/photo-api')[1]


def entry(data=b'x',**extra):
    return dict(id='photo',name='Кадр.jpg',size=len(data),sha256=hashlib.sha256(data).hexdigest(),**extra)


def collect(pump):
    result=bytearray();pump.start()
    try:
        while True:
            item=pump.take()
            if item is zs._END:break
            assert len(item)<=zs.CHUNK
            result.extend(item)
    finally:pump.abort();pump.join()
    return bytes(result)


def test_selected_order_mixed_storage_with_batches(monkeypatch):
    g=gallery();a,da=photo(g);b,db=photo(g,'КАДР.jpg');c,_=photo(g)
    class Remote:
        def read(self,key):return io.BytesIO(db)
    monkeypatch.setitem(core.STORES,'test-remote',Remote())
    with core.db(True) as con:
        con.execute("update photos set store_id='test-remote',position=1 where id=?",(b,))
        con.execute('update photos set position=2 where id=?',(a,))
    with zipfile.ZipFile(io.BytesIO(client.get(ticket(g,[a,b])).content)) as archive:
        assert archive.namelist()==['КАДР.jpg','Кадр (2).jpg']
        assert archive.read('КАДР.jpg')==db and archive.read('Кадр (2).jpg')==da
    assert not list((core.ROOT/'archives').iterdir())


def test_tickets_revalidate_permissions_versions_and_expiry():
    g=gallery();pid,_=photo(g);auth=publish(g);url=ticket(g,auth=auth)
    assert client.get(url,headers={'Range':'bytes=0-'}).status_code==416
    client.patch('/admin/galleries/'+g,json={'downloads':0},headers=owner)
    assert client.get(url).status_code==403
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=auth).status_code==403
    client.patch('/admin/galleries/'+g,json={'downloads':1},headers=owner)
    url=ticket(g,auth=auth)
    client.post('/admin/galleries/'+g+'/rotate',headers=owner)
    assert client.get(url).status_code in (401,404)
    url=ticket(g)
    with core.db(True) as con:con.execute('update zip_downloads set expires=0 where gallery=?',(g,))
    assert client.get(url).status_code==404


def test_foreign_missing_empty_and_limits(monkeypatch):
    g=gallery();a,_=photo(g);b,_=photo(g);other=gallery();c,_=photo(other)
    assert client.post('/galleries/'+g+'/zip-download',json={'ids':[a,c]},headers=owner).status_code==404
    assert client.post('/galleries/'+other+'/zip-download',json={},headers=publish(g)).status_code==404
    assert client.post('/galleries/'+gallery()+'/zip-download',json={},headers=owner).status_code==400
    monkeypatch.setattr(zs,'MAX_FILES',1)
    assert client.post('/galleries/'+g+'/zip-download',json={},headers=owner).status_code==400
    monkeypatch.setattr(zs,'MAX_NAMES',1)
    assert client.post('/galleries/'+g+'/zip-download',json={'ids':[a]},headers=owner).status_code==400


def test_legacy_metadata_only_and_old_cache_migration():
    g=gallery();p,data=photo(g)
    parts=client.post('/galleries/'+g+'/archives',json={},headers=owner).json()['parts']
    assert len(parts)==1 and parts[0]['ids']==[p]
    jid=client.post('/galleries/'+g+'/archive-part',json={'ids':[p]},headers=owner).json()['id']
    assert client.get('/jobs/'+jid,headers=owner).json()['state']=='ready'
    with core.db() as con:j=dict(con.execute('select * from jobs where id=?',(jid,)).fetchone())
    assert j['reserved']==0 and j['kind']=='archive_stream'
    # A ready pre-upgrade ticket still resolves, even after deleting its old ZIP.
    with core.db(True) as con:
        con.execute("update jobs set kind='archive' where id=?",(jid,))
        con.execute("insert into jobs(id,kind,gallery,state,created,reserved) values('old-pending','archive',?,'running',?,999)",(g,core.now()))
    url=client.post('/tickets',json={'kind':'archive','id':jid},headers=owner).json()['url'].split('/photo-api')[1]
    (core.ROOT/'archives'/jid).write_bytes(b'old-cache');(core.ROOT/'archives'/'old-pending.part').write_bytes(b'old-part')
    core.init()
    assert not list((core.ROOT/'archives').iterdir())
    with core.db() as con:
        j=con.execute("select * from jobs where id='old-pending'").fetchone()
        assert j['state']=='error' and j['reserved']==0
    with zipfile.ZipFile(io.BytesIO(client.get(url).content)) as archive:assert archive.read('Кадр.jpg')==data


def test_safe_unicode_casefold_names():
    names=zs.Names()
    assert names.next('../Кадр.jpg')=='Кадр.jpg'
    assert names.next('C:\\folder\\КАДР.jpg')=='КАДР (2).jpg'
    assert names.next('CON.jpg')=='_CON.jpg'
    assert '/' not in names.next('a/b/c?.jpg')
    assert len(names.next('я'*1000+'.jpg').encode('utf-16-le'))<=360
    assert not names.next('x. ').endswith((' ','.'))


@pytest.mark.parametrize('fault',['short','long','hash','disconnect','timeout'])
def test_failed_source_never_gets_central_directory(fault):
    data=b'x'*zs.CHUNK;p=entry(data)
    class Reader(io.BytesIO):
        def read(self,n):
            if fault=='disconnect':raise ConnectionResetError()
            if fault=='timeout':raise TimeoutError()
            return super().read(n)
    if fault=='short':data=data[:-1]
    if fault=='long':data+=b'y'
    if fault=='hash':p['sha256']='0'*64
    pump=zs.ZipPump(lambda:iter([p]),lambda _:None,lambda _:Reader(data))
    content=collect(pump)
    assert pump.error is not None and not pump.thread.is_alive()
    assert b'PK\x05\x06' not in content
    with pytest.raises(zipfile.BadZipFile):zipfile.ZipFile(io.BytesIO(content))


def test_backpressure_and_cancel_are_bounded():
    class Reader:
        def __init__(self):self.count=0;self.closed=False
        def read(self,n):assert n==zs.CHUNK;self.count+=n;return b'x'*n
        def close(self):self.closed=True
    reader=Reader();pump=zs.ZipPump(lambda:iter([entry(size_hint=1)]),lambda _:None,lambda _:reader)
    # Source can be arbitrarily large; stopping consumption must stop source reads.
    p=entry();p['size']=10**12;pump.entries=lambda:iter([p]);pump.start()
    deadline=time.monotonic()+2
    while pump.output.qsize()<4 and time.monotonic()<deadline:time.sleep(.01)
    before=reader.count;time.sleep(.15)
    assert reader.count==before and before<=6*zs.CHUNK
    assert pump.max_queued==4
    pump.abort();pump.join()
    assert not pump.thread.is_alive() and reader.closed


def test_single_slot_busy_and_retry():
    slot=zs.Slot()
    try:
        with pytest.raises(Exception) as ex:zs.Slot()
        assert ex.value.status_code==429
    finally:slot.close()
    zs.Slot().close()


def test_ftps_incomplete_close_aborts_without_unwrap_or_pool_reuse():
    class DataSocket:
        def __init__(self):self.shutdowns=0;self.unwrapped=0
        def makefile(self,*a):return io.BytesIO(b'original')
        def shutdown(self,*a):self.shutdowns+=1
        def close(self):pass
        def unwrap(self):self.unwrapped+=1;return self
    class FTP:
        def __init__(self):self.sock=DataSocket();self.responses=0;self.closed=False
        def voidresp(self):self.responses+=1
        def close(self):self.closed=True
    class Owner:
        def __init__(self):self.reused=0
        def release(self,f):self.reused+=1
    data=DataSocket();ftp=FTP();adapter=Owner();r=RemoteReader(ftp,data,adapter)
    r.read(2);r.close()
    assert r.closed and data.shutdowns and not data.unwrapped and not ftp.responses and not adapter.reused
    data=DataSocket();ftp=FTP();r=RemoteReader(ftp,data,adapter)
    assert r.read(64)==b'original';r.close()
    assert data.unwrapped==1 and ftp.responses==1 and adapter.reused==1


def test_ftps_abort_interrupts_blocking_read():
    source,peer=socket.socketpair()
    class FTP:
        sock=None
        def close(self):pass
    class Owner:
        def release(self,f):raise AssertionError('aborted connection reused')
    reader=RemoteReader(FTP(),source,Owner());done=threading.Event()
    def run():
        try:reader.read(65536)
        except OSError:pass
        finally:reader.close();done.set()
    worker=threading.Thread(target=run);worker.start();reader.abort()
    assert done.wait(1);peer.close();worker.join()


def test_disconnect_and_revocation_abort_blocked_source_release_slot():
    async def exercise(revoke):
        event=threading.Event();started=threading.Event();revoked=False
        class Reader:
            def read(self,n):started.set();event.wait(5);return b''
            def abort(self):event.set()
            def close(self):pass
        def check(pid):
            if revoked:raise PermissionError()
        pump=zs.ZipPump(lambda:iter([entry()]),check,lambda _:Reader())
        response=zs.ZipResponse(pump,zs.Slot(),'test.zip')
        async def receive():
            nonlocal revoked
            await anyio.to_thread.run_sync(started.wait)
            if revoke:
                revoked=True;await anyio.sleep(2)
            return {'type':'http.disconnect'}
        async def send(message):pass
        scope={'type':'http','method':'GET','headers':[],'asgi':{'spec_version':'2.3'}}
        try:await response(scope,receive,send)
        except BaseException:pass
        assert event.is_set() and not pump.thread.is_alive()
        zs.Slot().close()
    asyncio.run(exercise(False));asyncio.run(exercise(True))


def test_deleted_selection_aborts_audit_even_outside_current_file():
    g=gallery();a,_=photo(g);b,_=photo(g)
    with core.db() as con:
        session=con.execute('select * from sessions where hash=?',(core.digest(owner['Authorization'][7:]),)).fetchone()
        version=con.execute('select version from galleries where id=?',(g,)).fetchone()[0]
    response=zs.response_for((session['hash'],g,version,[a,b],'test.zip'),Request({'type':'http','headers':[]}))
    try:
        with core.db(True) as con:con.execute("update photos set state='deleting' where id=?",(b,))
        with pytest.raises(Exception) as error:response.pump.check(None)
        assert error.value.status_code==404
    finally:response.slot.close()


def test_busy_reported_before_browser_navigation():
    g=gallery();photo(g);slot=zs.Slot()
    try:
        result=client.post('/galleries/'+g+'/zip-download',json={},headers=owner)
        assert result.status_code==429 and result.headers['retry-after']=='5'
    finally:slot.close()


def test_finished_transfer_with_failed_ftp_ack_is_not_reused():
    class Data:
        def makefile(self,*a):return io.BytesIO(b'')
        def unwrap(self):return self
        def close(self):pass
        def shutdown(self,*a):pass
    class FTP:
        sock=None
        def voidresp(self):raise TimeoutError('missing transfer acknowledgement')
        def close(self):pass
    class Owner:
        def release(self,f):raise AssertionError('damaged connection reused')
    reader=RemoteReader(FTP(),Data(),Owner());reader.read(1)
    with pytest.raises(TimeoutError):reader.close()
    assert reader.closed and reader.aborted


@pytest.fixture
def ftps_server(tmp_path,monkeypatch):
    import socketserver,ssl,datetime,base64
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from ftp_storage import CancellableFTPS
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=1)).not_valid_after(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True).sign(key,hashes.SHA256())
    certificate=cert.public_bytes(serialization.Encoding.PEM);cert_path=tmp_path/'test.pem';cert_path.write_bytes(certificate)
    key_path=tmp_path/'test.key';key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert_path,key_path)
    state={'logins':0,'stall':False,'handshake':threading.Event()};data=bytes(range(256))*1025
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            control=self.request;control.settimeout(3);file=control.makefile('rb');passive=None
            def reply(value):control.sendall((value+'\r\n').encode())
            try:
                reply('220 isolated FTPS')
                while line:=file.readline():
                    command=line.decode().strip().split(' ',1)[0]
                    if command=='AUTH':
                        reply('234 TLS');state['handshake'].set()
                        if state['stall']:
                            time.sleep(1);return
                        file.close();control=context.wrap_socket(control,server_side=True);file=control.makefile('rb')
                    elif command=='USER':reply('331 Password')
                    elif command=='PASS':state['logins']+=1;reply('230 Logged in')
                    elif command in ('PBSZ','PROT','TYPE','NOOP'):reply('200 OK')
                    elif command=='CWD':reply('250 OK')
                    elif command=='PASV':
                        passive=socket.socket();passive.bind(('127.0.0.1',0));passive.listen(1);passive.settimeout(3)
                        port=passive.getsockname()[1];reply(f'227 Passive (127,0,0,1,{port//256},{port%256})')
                    elif command=='RETR':
                        source,_=passive.accept();passive.close();passive=None
                        reply('150 Data');source=context.wrap_socket(source,server_side=True);source.settimeout(3)
                        try:source.sendall(data);source.unwrap().close();reply('226 Complete')
                        finally:source.close()
                    else:reply('500 Unsupported')
            except (OSError,ValueError):pass
            finally:
                file.close();control.close()
                if passive:passive.close()
    class Server(socketserver.ThreadingTCPServer):allow_reuse_address=True;daemon_threads=True
    server=Server(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    original=CancellableFTPS.connect
    monkeypatch.setattr(CancellableFTPS,'connect',lambda self,host,port:original(self,'127.0.0.1',server.server_address[1]))
    for key,value in {'FTP_HOST':'localhost','FTP_USER':'test','FTP_PASSWORD':'test','FTP_CERT_BASE64':base64.b64encode(certificate).decode()}.items():monkeypatch.setenv(key,value)
    try:yield state,data
    finally:server.shutdown();server.server_close();thread.join(2)


def test_real_tls_protocol_pooling_and_abort(ftps_server):
    from ftp_storage import FTPStorage
    state,data=ftps_server;storage=FTPStorage()
    for _ in range(2):
        with storage.read('test.jpg') as source:assert hashlib.file_digest(source,'sha256').digest()==hashlib.sha256(data).digest()
    assert state['logins']==1
    source=storage.read('test.jpg');assert source.read(64)==data[:64];source.abort();source.close()
    assert getattr(storage.pool,'connection',None) is None
    with storage.read('test.jpg') as source:
        assert hashlib.file_digest(source,'sha256').digest()==hashlib.sha256(data).digest()
    assert state['logins']==2;storage.close_idle()


def test_cancel_during_control_tls_handshake(ftps_server):
    from ftp_storage import FTPStorage
    state,_=ftps_server;state['stall']=True;reader=FTPStorage().read('test.jpg');finished=threading.Event()
    def read():
        try:reader.read(65536)
        except (OSError,ValueError):pass
        finally:reader.close();finished.set()
    worker=threading.Thread(target=read,daemon=True);worker.start()
    assert state['handshake'].wait(2);reader.abort()
    assert finished.wait(1);worker.join()


def test_large_source_streams_in_mib_blocks_with_bounded_heap():
    import tracemalloc
    block=b'x'*zs.CHUNK;count=64
    sha=hashlib.sha256()
    for _ in range(count):sha.update(block)
    class Reader:
        def __init__(self):self.remaining=count;self.closed=False;self.read_sizes=[]
        def read(self,n):
            self.read_sizes.append(n)
            if not self.remaining:return b''
            self.remaining-=1
            # New blocks ensure the test detects retained file content, instead
            # of hiding it behind a shared immutable source buffer.
            return bytes(bytearray(block))
        def close(self):self.closed=True
    source=Reader();p=entry();p.update(size=count*zs.CHUNK,sha256=sha.hexdigest())
    pump=zs.ZipPump(lambda:iter([p]),lambda _:None,lambda _:source)
    transferred=0;full_blocks=0
    tracemalloc.start()
    try:
        pump.start()
        while True:
            item=pump.take()
            if item is zs._END:break
            assert len(item)<=1024*1024
            full_blocks+=len(item)==1024*1024
            transferred+=len(item)
            # Do not retain the archive: act as a streaming receiver.
        _,peak=tracemalloc.get_traced_memory()
    finally:
        pump.abort();pump.join();tracemalloc.stop()
    assert pump.error is None and source.closed
    assert transferred>count*zs.CHUNK and full_blocks>=count
    assert set(source.read_sizes)=={1024*1024}
    assert pump.max_queued<=4 and peak<16*1024**2


def test_ftps_zip_uses_mib_reads_and_preserves_original(ftps_server):
    from ftp_storage import FTPStorage
    _,data=ftps_server;storage=FTPStorage();requests=[]
    class Reader:
        def __init__(self):self.source=storage.read('test.jpg')
        def read(self,n):requests.append(n);return self.source.read(n)
        def close(self):self.source.close()
        def abort(self):self.source.abort()
    pump=zs.ZipPump(lambda:iter([entry(data)]),lambda _:None,lambda _:Reader())
    result=collect(pump)
    assert pump.error is None and set(requests)=={1024*1024}
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        with archive.open(archive.namelist()[0]) as source:
            assert hashlib.file_digest(source,'sha256').digest()==hashlib.sha256(data).digest()
    storage.close_idle()
