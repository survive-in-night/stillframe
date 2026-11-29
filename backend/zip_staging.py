"""Bounded verified original batches; the ZIP itself is never written to disk."""
import hashlib,shutil,ftplib,ssl,logging
from pathlib import Path
from core import ROOT,db,uid,admit,RESERVE

BATCH_COUNT=3
BATCH_BYTES=128*1024**2
BLOCK=1024**2
CACHE=ROOT/'zip-staging'


def cleanup_orphans():
    # Caller owns the process-wide ZIP slot; no live download can own these files.
    CACHE.mkdir(mode=0o700,exist_ok=True)
    for folder in CACHE.iterdir():
        if folder.is_symlink() or not folder.is_dir():continue
        if len(folder.name)!=32 or any(x not in '0123456789abcdef' for x in folder.name):continue
        if folder.resolve().parent!=CACHE.resolve():continue
        for file in folder.iterdir():
            if file.is_file() or file.is_symlink():file.unlink(missing_ok=True)
        folder.rmdir()
    with db(True) as c:c.execute('delete from zip_staging_reservations')


class StagedBatches:
    def __init__(self,pump):
        self.pump=pump;self.identifier=uid();self.folder=CACHE/self.identifier
        self.paths=set();self.reserved=False;self.first=True
        self.files_ready=0;self.bytes_ready=0;self.max_bytes=0;self.max_files=0

    def reserve(self,amount):
        if not amount:return
        with db(True) as c:
            admit(c,amount,'staging')
            c.execute('insert into zip_staging_reservations values(?,?)',(self.identifier,amount))
        self.reserved=True
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=False)

    def account_write(self,count):
        with db(True) as c:
            # Bytes already on disk replace, rather than duplicate, their reserve.
            c.execute('update zip_staging_reservations set remaining=remaining-? where id=?',(count,self.identifier))
            outstanding=c.execute('select coalesce(sum(remaining),0) from zip_staging_reservations').fetchone()[0]
            outstanding+=c.execute('select coalesce(sum(size-offset),0) from uploads').fetchone()[0]
            outstanding+=c.execute("select coalesce(sum(reserved),0) from jobs where state in ('queued','running')").fetchone()[0]
            if shutil.disk_usage(ROOT).free-outstanding<RESERVE:
                raise ValueError('Недостаточно места для подготовки фотографий: сохраняется резерв 6 ГиБ')

    def stage(self,photo,index):
        for attempt in range(3):
            self.attempt_bytes=0
            try:return self.stage_once(photo,index)
            except (ConnectionError,TimeoutError,EOFError,ftplib.error_temp,ssl.SSLError) as exc:
                if attempt==2:raise
                logging.getLogger(__name__).warning('Retrying original batch transfer (%d/3): %s',attempt+1,type(exc).__name__)
                # Restore the unused reserve before removing this attempt's
                # partial copy. Other writers never observe unreserved space.
                with db(True) as c:
                    c.execute('update zip_staging_reservations set remaining=remaining+? where id=?',(self.attempt_bytes,self.identifier))
                path=self.folder/(str(index)+'.part');path.unlink(missing_ok=True);self.paths.discard(path)
                self.pump.stop.wait(.5*(attempt+1));self.pump.ensure_active()

    def stage_once(self,photo,index):
        self.pump.check(photo['id']);self.pump.current=photo['id']
        path=self.folder/(str(index)+'.part');self.paths.add(path)
        source=self.pump.read(photo)
        with self.pump.lock:self.pump.reader=source
        size=0;sha=hashlib.sha256()
        try:
            with path.open('xb') as target:
                while True:
                    self.pump.ensure_active();data=source.read(BLOCK)
                    if not data:break
                    size+=len(data)
                    if size>photo['size']:raise ValueError('Размер оригинала изменился')
                    target.write(data);target.flush();sha.update(data);self.account_write(len(data));self.attempt_bytes+=len(data)
            if size!=photo['size'] or sha.hexdigest()!=photo['sha256']:
                raise ValueError('Оригинал повреждён или передан не полностью')
            self.pump.check(photo['id'])
        except BaseException:
            abort=getattr(source,'abort',None)
            if abort:abort()
            raise
        finally:
            try:source.close()
            finally:
                with self.pump.lock:self.pump.reader=None
        final=path.with_suffix('.original');path.replace(final);self.paths.remove(path);self.paths.add(final)
        self.files_ready+=1;self.bytes_ready+=size
        return {**photo,'_staged_path':final}

    def release_batch(self):
        for path in list(self.paths):path.unlink(missing_ok=True);self.paths.discard(path)
        if self.reserved:
            with db(True) as c:c.execute('delete from zip_staging_reservations where id=?',(self.identifier,))
            self.reserved=False
        if self.folder.exists():self.folder.rmdir()

    def iter(self,entries):
        batch=[];total=0
        try:
            for photo in entries:
                remote=photo['store_id']!='local'
                amount=photo['size'] if remote else 0
                if amount>BATCH_BYTES:raise ValueError('Оригинал превышает лимит подготовки одной партии')
                if batch and (len(batch)>=BATCH_COUNT or total+amount>BATCH_BYTES):
                    yield from self.emit(batch,total);batch=[];total=0
                    # Until the browser starts receiving, prepare only the first
                    # batch, even when its ZIP output fits in the small queue.
                    while not self.pump.consumer_started.wait(.1):self.pump.ensure_active()
                batch.append(photo);total+=amount
            if batch:yield from self.emit(batch,total)
        finally:
            self.release_batch()
            close=getattr(entries,'close',None)
            if close:close()

    def emit(self,batch,total):
        try:
            self.reserve(total);prepared=[]
            for index,photo in enumerate(batch):
                self.pump.ensure_active()
                prepared.append(self.stage(photo,index) if photo['store_id']!='local' else photo)
            # No FTPS control connection should sit idle while a slow browser
            # receives local copies. Reuse within a batch, reconnect for the next.
            self.close_stores(batch)
            self.max_files=max(self.max_files,len(self.paths));self.max_bytes=max(self.max_bytes,total)
            if self.first:self.first=False;self.pump.ready.set()
            for photo in prepared:
                self.pump.ensure_active();yield photo
                path=photo.get('_staged_path')
                if path:path.unlink(missing_ok=True);self.paths.discard(path)
        finally:
            self.close_stores(batch)
            self.release_batch()

    def close_stores(self,batch):
        from core import store
        for identifier in {p['store_id'] for p in batch if p['store_id']!='local'}:
            close=getattr(store(identifier),'close_idle',None)
            if close:close()
