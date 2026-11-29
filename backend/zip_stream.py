"""Bounded, cancellable ZIP64 transmission with small verified original batches."""
import hashlib,io,json,os,queue,re,threading,unicodedata,zipfile
from urllib.parse import quote
import anyio
from starlette.responses import StreamingResponse
from fastapi import HTTPException
from core import db,store,uid,digest,now,ROOT,PUBLIC_API_ORIGIN

CHUNK=1024*1024
MAX_FILES=100000
MAX_NAMES=16*1024*1024
_END=object()

class StreamAborted(Exception):pass

class Names:
    def __init__(self):self.used=set();self.counters={};self.bytes=0
    def next(self,name):
        name=unicodedata.normalize('NFC',str(name).replace('\\','/').split('/')[-1])
        name=re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]','_',name).strip(' .') or 'Фото'
        while len(name.encode('utf-16-le'))>360:name=name[:-1]
        if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)',name,re.I):name='_'+name
        base,ext=os.path.splitext(name);candidate=name;key=name.casefold();number=self.counters.get(key,2)
        while candidate.casefold() in self.used:candidate=f'{base} ({number}){ext}';number+=1
        if candidate!=name:self.counters[key]=number
        self.used.add(key if candidate==name else candidate.casefold());self.bytes+=len(candidate.encode('utf8'))
        if self.bytes>MAX_NAMES:raise ValueError('Слишком большой объём имён файлов в архиве')
        return candidate

class Sink:
    def __init__(self,pump):self.pump=pump;self.offset=0;self.failed=False;self.pending=bytearray()
    def write(self,data):
        if self.failed or self.pump.stop.is_set():raise StreamAborted()
        # Coalesce tiny ZIP headers/directory records, without buffering a whole
        # member. At most one extra CHUNK-sized block exists outside the queue.
        view=memoryview(data)
        while view:
            count=min(CHUNK-len(self.pending),len(view));self.pending.extend(view[:count]);view=view[count:]
            if len(self.pending)==CHUNK:self.flush()
        self.offset+=len(data);return len(data)
    def tell(self):return self.offset
    def seek(self,*args):raise io.UnsupportedOperation('unseekable ZIP stream')
    def flush(self):
        if self.failed or self.pump.stop.is_set():raise StreamAborted()
        if self.pending:self.pump.put(bytes(self.pending));self.pending.clear()

class ZipPump:
    def __init__(self,entries,check,read=None,prechecked=False,stage=False):
        self.entries=entries;self.check=check;self.read=read or (lambda p:store(p['store_id']).read(p['object_key']))
        self.prechecked=prechecked
        self.output=queue.Queue(maxsize=4);self.stop=threading.Event();self.lock=threading.Lock()
        self.reader=None;self.current=None;self.error=None;self.sink=Sink(self);self.thread=None
        self.ready=threading.Event();self.done=threading.Event();self.consumer_started=threading.Event();self.stager=None
        if stage:
            from zip_staging import StagedBatches
            self.stager=StagedBatches(self)
        self.max_queued=0;self.bytes_sent=0
    def put(self,data):
        while not self.stop.is_set():
            try:self.output.put(data,timeout=.1);self.max_queued=max(self.max_queued,self.output.qsize());return
            except queue.Full:continue
        raise StreamAborted()
    def abort(self):
        self.stop.set()
        while True:
            try:self.output.get_nowait()
            except queue.Empty:break
        with self.lock:reader=self.reader
        if reader is not None:
            abort=getattr(reader,'abort',None)
            if abort:
                try:abort()
                except Exception:pass
    def ensure_active(self):
        if self.stop.is_set():raise StreamAborted()
    def produce(self):
        archive=None;iterator=None;names=Names()
        try:
            archive=zipfile.ZipFile(self.sink,'w',compression=zipfile.ZIP_STORED,allowZip64=True)
            iterator=self.entries()
            if self.stager:iterator=self.stager.iter(iterator)
            else:self.ready.set()
            for index,p in enumerate(iterator):
                if index>=MAX_FILES:raise ValueError('Слишком много фотографий')
                if self.stop.is_set():raise StreamAborted()
                self.current=p['id']
                if not self.prechecked:self.check(p['id'])
                reader=p['_staged_path'].open('rb') if p.get('_staged_path') else self.read(p)
                with self.lock:self.reader=reader
                try:
                    if self.stop.is_set():raise StreamAborted()
                    info=zipfile.ZipInfo(names.next(p['name']),date_time=(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_STORED;info.file_size=p['size']
                    info.external_attr=0o100644<<16
                    with archive.open(info,'w',force_zip64=True) as member:
                        size=0;sha=hashlib.sha256()
                        while True:
                            if self.stop.is_set():raise StreamAborted()
                            data=reader.read(CHUNK)
                            if not data:break
                            size+=len(data)
                            if size>p['size']:self.sink.failed=True;raise ValueError('Размер оригинала изменился')
                            sha.update(data);member.write(data)
                        if size!=p['size'] or sha.hexdigest()!=p['sha256']:
                            self.sink.failed=True;raise ValueError('Оригинал повреждён или передан не полностью')
                finally:
                    if self.stop.is_set() or self.sink.failed:
                        abort=getattr(reader,'abort',None)
                        if abort:abort()
                    try:reader.close()
                    finally:
                        with self.lock:self.reader=None
            self.current=None;self.check(None)
            if self.stop.is_set():raise StreamAborted()
            archive.close();archive=None
        except BaseException as exc:
            self.error=exc;self.sink.failed=True
        finally:
            close_iterator=getattr(iterator,'close',None)
            if close_iterator:
                try:close_iterator()
                except Exception:pass
            if archive is not None:
                try:archive.close()
                except Exception:pass
            # These adapters use thread-local connections. Close the producer's idle
            # connection here rather than retaining an FTPS socket after thread exit.
            from core import STORES
            for adapter in STORES.values():
                close=getattr(adapter,'close_idle',None)
                if close:
                    try:close()
                    except Exception:pass
            if not self.stop.is_set():
                try:self.put(_END)
                except StreamAborted:pass
            self.done.set()
    def start(self):
        self.thread=threading.Thread(target=self.produce,name='streaming-zip',daemon=True);self.thread.start()
    def take(self):
        self.consumer_started.set()
        while not self.stop.is_set():
            try:return self.output.get(timeout=.1)
            except queue.Empty:continue
        raise StreamAborted()
    def join(self,timeout=2):
        if self.thread:self.thread.join(timeout)
    async def body(self):
        while True:
            item=await anyio.to_thread.run_sync(self.take,abandon_on_cancel=True)
            if item is _END:
                if self.error:raise StreamAborted('Передача архива прервана') from self.error
                return
            self.bytes_sent+=len(item);yield item

class Slot:
    def __init__(self):
        self.file=(ROOT/'zip-stream.lock').open('a+b');self.closed=False
        try:
            if os.name=='nt':
                import msvcrt
                
                if self.file.tell()==0:self.file.write(b'0');self.file.flush()
                self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.file.close();raise HTTPException(429,'Архив уже скачивается. Повторите позже',headers={'Retry-After':'5'})
    def close(self):
        if self.closed:return
        self.closed=True
        if os.name=='nt':
            import msvcrt
            self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
        self.file.close()

class ZipResponse(StreamingResponse):
    def __init__(self,pump,slot,filename):
        self.pump=pump;self.slot=slot
        super().__init__(pump.body(),media_type='application/zip',headers={'Content-Disposition':"attachment; filename=Photos.zip; filename*=UTF-8''"+quote(filename),'X-Accel-Buffering':'no','Cache-Control':'no-store','Accept-Ranges':'none'})
    async def __call__(self,scope,receive,send):
        async def watch():
            while True:
                await anyio.sleep(.5)
                try:await anyio.to_thread.run_sync(lambda:self.pump.check(None))
                except Exception:
                    self.pump.abort();raise StreamAborted('Доступ отозван')
        if self.pump.thread is None:self.pump.start()
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(watch)
                await super().__call__(scope,receive,send)
                tasks.cancel_scope.cancel()
        finally:
            self.pump.abort()
            with anyio.CancelScope(shield=True):await anyio.to_thread.run_sync(self.pump.join)
            if self.pump.thread.is_alive():
                # Keep the cross-process slot until the cancelled producer actually exits.
                def release_later():self.pump.join(None);self.slot.close()
                threading.Thread(target=release_later,daemon=True).start()
            else:self.slot.close()


def authorize(c,session_hash,gid,version,pid=None):
    from app import valid_session,gallery_access
    session=valid_session(c,session_hash);g=gallery_access(c,session,gid)
    if g['version']!=version:raise HTTPException(404,'Доступ отозван')
    if session['role']!='owner' and not g['downloads']:raise HTTPException(403,'Скачивание отключено')
    if pid and not c.execute("select 1 from photos where id=? and gallery=? and state='ready'",(pid,gid)).fetchone():raise HTTPException(404)
    return g

def selection(c,gid,ids):
    if not isinstance(ids,list) or len(ids)>MAX_FILES or not all(isinstance(x,str) for x in ids):raise ValueError('Некорректный выбор фотографий')
    chosen=set(ids);found=[];names=Names();size=0
    for p in c.execute("select id,name,size from photos where gallery=? and state='ready' order by position,id",(gid,)):
        if chosen and p['id'] not in chosen:continue
        found.append(p['id']);names.next(p['name']);size+=p['size']
        if len(found)>MAX_FILES:raise ValueError('В одном архиве поддерживается до 100000 фотографий')
    if chosen and len(found)!=len(chosen):raise HTTPException(404,'Фотография недоступна')
    if not found:raise ValueError('В галерее нет готовых фотографий')
    return found,size

def create_download(c,gid,ids,session):
    from app import gallery_access
    g=gallery_access(c,session,gid);authorize(c,session['hash'],gid,g['version'])
    ids,size=selection(c,gid,ids);identifier=uid();token=uid()+uid();filename=Names().next(g['title'] or 'Фотографии')+'.zip'
    c.execute('insert into zip_downloads values(?,?,?,?,?,?,?)',(identifier,session['hash'],gid,g['version'],json.dumps(ids),filename,now()+900))
    c.execute('insert into tickets values(?,?,?,?,?)',(digest(token),session['hash'],'zip-stream',identifier,now()+900))
    return {'url':PUBLIC_API_ORIGIN+'/zip/'+token,'count':len(ids),'size':size,'filename':filename}

def response_for(spec,request,slot=None):
    acquired=slot or Slot()
    try:
        if request.headers.get('range'):raise HTTPException(416,'Повторите скачивание с начала')
        from zip_staging import cleanup_orphans
        cleanup_orphans()
        session_hash,gid,version,ids,filename=spec
        snapshot=json.dumps(ids,separators=(',',':'))
        audited_version=-1
        def check(pid):
            nonlocal audited_version
            with db() as c:
                authorize(c,session_hash,gid,version,pid)
                if pid is None:
                    row=c.execute('select version from gallery_media_versions where gallery=?',(gid,)).fetchone()
                    observed=row[0] if row else 0
                    # Database triggers make deletions observable in O(1).
                    # Scan the snapshot only initially or after a state change,
                    # rather than parsing 100000 IDs every half-second.
                    if observed!=audited_version:
                        if c.execute("select 1 from json_each(?) wanted where not exists (select 1 from photos p where p.id=wanted.value and p.gallery=? and p.state='ready') limit 1",(snapshot,gid)).fetchone():raise HTTPException(404,'Фотография недоступна')
                        audited_version=observed
        check(None)
        def entries():
            # Reuse one read-only connection in the producer thread. Each SELECT
            # completes before yielding; no transaction pins a stale snapshot.
            with db() as c:
                for pid in ids:
                    authorize(c,session_hash,gid,version,pid)
                    p=c.execute("select id,name,size,sha256,store_id,object_key from photos where id=? and gallery=? and state='ready'",(pid,gid)).fetchone()
                    if not p:raise HTTPException(404)
                    yield dict(p)
        return ZipResponse(ZipPump(entries,check,prechecked=True,stage=True),acquired,filename)
    except BaseException:acquired.close();raise


def legacy_response(job,session_hash,request):
    if job['session']!=session_hash or job['state']!='ready':raise HTTPException(404)
    with db() as c:
        from app import valid_session,gallery_access
        s=valid_session(c,session_hash);g=gallery_access(c,s,job['gallery'])
        authorize(c,session_hash,g['id'],g['version'])
    slot=Slot()
    try:
        with db() as c:ids,_=selection(c,g['id'],json.loads(job['payload']))
        return response_for((session_hash,g['id'],g['version'],ids,'Фотографии.zip'),request,slot)
    except BaseException:slot.close();raise


def ticket_row(token):
    with db() as c:
        row=c.execute("select z.id,z.session,z.gallery,z.version,z.filename,z.expires from tickets t join zip_downloads z on z.id=t.object where t.hash=? and t.kind='zip-stream' and t.expires>? and z.expires>?",(digest(token),now(),now())).fetchone()
        if not row:raise HTTPException(404)
        authorize(c,row['session'],row['gallery'],row['version'])
        return dict(row)


def ticket_response(row,request):
    slot=Slot()
    try:
        with db() as c:
            selection_row=c.execute('select selection from zip_downloads where id=?',(row['id'],)).fetchone()
            if not selection_row:raise HTTPException(404)
            ids=json.loads(selection_row[0])
        spec=(row['session'],row['gallery'],row['version'],ids,row['filename'])
        return response_for(spec,request,slot)
    except BaseException:slot.close();raise


def register(app):
    from app import auth
    from fastapi import Depends,Request
    from zip_staging import cleanup_orphans
    try:
        slot=Slot()
    except HTTPException:pass
    else:
        try:cleanup_orphans()
        finally:slot.close()

    @app.post('/galleries/{gid}/zip-download')
    def prepare(gid:str,body:dict,s=Depends(auth)):
        with db() as c:
            from app import gallery_access
            g=gallery_access(c,s,gid);authorize(c,s['hash'],gid,g['version'])
        probe=Slot();probe.close()
        with db(True) as c:data=create_download(c,gid,body.get('ids',[]),s)
        if body.get('prepare') is True:
            import zip_prepare
            token=data['url'].rsplit('/',1)[1];row=ticket_row(token)
            response=ticket_response(row,Request({'type':'http','headers':[]}))
            try:zip_prepare.start(token,response,row['expires'])
            except BaseException:response.pump.abort();response.pump.join();response.slot.close();raise
            data.update(state='preparing',status_url=PUBLIC_API_ORIGIN+'/zip/'+token+'/status',cancel_url=PUBLIC_API_ORIGIN+'/zip/'+token+'/cancel')
        return data

    @app.get('/zip/{token}/status')
    def preparation_status(token:str,s=Depends(auth)):
        import zip_prepare
        row=ticket_row(token)
        if row['session']!=s['hash']:raise HTTPException(404)
        preparation=zip_prepare.get(token)
        if not preparation:raise HTTPException(410,'Подготовка не найдена. Запустите скачивание снова')
        return preparation.status()

    @app.post('/zip/{token}/cancel')
    def preparation_cancel(token:str,s=Depends(auth)):
        import zip_prepare
        row=ticket_row(token)
        if row['session']!=s['hash']:raise HTTPException(404)
        preparation=zip_prepare.get(token)
        if preparation:
            with preparation.lock:
                if preparation.claimed:raise HTTPException(409,'Отмените скачивание в загрузках браузера')
            preparation.close()
        return {'cancelled':True}

    @app.get('/zip/{token}')
    def download(token:str,request:Request):
        import zip_prepare
        row=ticket_row(token)
        if request.headers.get('range'):raise HTTPException(416,'Повторите скачивание с начала')
        preparation=zip_prepare.get(token)
        if preparation:return preparation.claim()
        return ticket_response(row,request)
