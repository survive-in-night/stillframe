import os, sqlite3, secrets, hashlib, time, json, shutil
from pathlib import Path
from contextlib import contextmanager
from cryptography.fernet import Fernet
from storage import LocalStorage

GIB = 1024**3
ROOT = Path(os.environ.get('DATA_DIR', '/data'))
ROOT.mkdir(parents=True, exist_ok=True)
for folder in ('uploads', 'previews', 'archives','renders','zip-staging'): (ROOT / folder).mkdir(exist_ok=True)
DB = ROOT / 'gallery.sqlite'
FERNET = Fernet(os.environ['GALLERY_KEY'].encode())
STORES = {'local': LocalStorage(ROOT / 'originals')}
if os.environ.get('FTP_HOST'):
    from ftp_storage import FTPStorage
    STORES['ftp']=FTPStorage()
RESERVE = int(os.environ.get('DISK_RESERVE_BYTES', 6*GIB))
LOCAL_LIMIT = 6*GIB
PUBLIC_API_ORIGIN=os.environ.get('PUBLIC_API_ORIGIN','/photo-api').rstrip('/')
def now(): return int(time.time())
def uid(): return secrets.token_hex(16)
def digest(value): return hashlib.sha256(value.encode()).hexdigest()
@contextmanager
def db(write=False):
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute('pragma foreign_keys=on')
    if write: c.execute('begin immediate')
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()
def init():
    with db() as c:
        c.execute('pragma journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS stores(id TEXT PRIMARY KEY,quota INTEGER NOT NULL,reserve_percent INTEGER NOT NULL DEFAULT 0,enabled INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS galleries(id TEXT PRIMARY KEY,title TEXT,description TEXT DEFAULT '',date TEXT DEFAULT '',status TEXT DEFAULT 'draft',token_hash TEXT UNIQUE,token_enc TEXT,password TEXT,expires INTEGER,version INTEGER DEFAULT 1,downloads INTEGER DEFAULT 1,cover TEXT,focus_x INTEGER DEFAULT 50,focus_y INTEGER DEFAULT 50,store_id TEXT DEFAULT 'local',created INTEGER);
        CREATE TABLE IF NOT EXISTS photos(id TEXT PRIMARY KEY,gallery TEXT REFERENCES galleries(id),name TEXT,size INTEGER,sha256 TEXT,store_id TEXT,object_key TEXT,state TEXT DEFAULT 'pending',error TEXT,position INTEGER,width INTEGER,height INTEGER,UNIQUE(gallery,sha256));
        CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,gallery TEXT REFERENCES galleries(id),name TEXT,size INTEGER,offset INTEGER DEFAULT 0,created INTEGER,sha256 TEXT);
        CREATE TABLE IF NOT EXISTS fingerprints(photo TEXT PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,pixels TEXT NOT NULL,visual TEXT NOT NULL,source TEXT,capture TEXT);
        CREATE TABLE IF NOT EXISTS mosaic_orders(gallery TEXT PRIMARY KEY REFERENCES galleries(id) ON DELETE CASCADE,config TEXT,ids TEXT);
        CREATE TABLE IF NOT EXISTS photo_palettes(photo TEXT PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,revision TEXT,colors TEXT);
        CREATE TABLE IF NOT EXISTS editorial(photo TEXT PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, context TEXT NOT NULL, result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS comparisons(upload TEXT PRIMARY KEY REFERENCES uploads(id) ON DELETE CASCADE,candidates TEXT NOT NULL,decision TEXT,target TEXT,target_sha TEXT);
        CREATE TABLE IF NOT EXISTS replacements(upload TEXT PRIMARY KEY,gallery TEXT REFERENCES galleries(id) ON DELETE CASCADE,created INTEGER,outcome TEXT DEFAULT 'updated');
        CREATE TABLE IF NOT EXISTS retired_objects(store_id TEXT,object_key TEXT PRIMARY KEY,size INTEGER,preview TEXT,created INTEGER);
        CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,role TEXT,gallery TEXT,version INTEGER,expires INTEGER);
        CREATE TABLE IF NOT EXISTS tickets(hash TEXT PRIMARY KEY,session TEXT,kind TEXT,object TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS zip_downloads(id TEXT PRIMARY KEY,session TEXT,gallery TEXT,version INTEGER,selection TEXT,filename TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS zip_staging_reservations(id TEXT PRIMARY KEY,remaining INTEGER NOT NULL CHECK(remaining>=0));
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT,gallery TEXT,session TEXT,payload TEXT,state TEXT DEFAULT 'queued',error TEXT,created INTEGER,reserved INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS attempts(ip TEXT PRIMARY KEY,count INTEGER,until INTEGER);
        CREATE TABLE IF NOT EXISTS gallery_media_versions(gallery TEXT PRIMARY KEY,version INTEGER NOT NULL);
        CREATE TRIGGER IF NOT EXISTS zip_photo_deleted AFTER DELETE ON photos BEGIN
            INSERT INTO gallery_media_versions VALUES(OLD.gallery,1) ON CONFLICT(gallery) DO UPDATE SET version=version+1;
        END;
        CREATE TRIGGER IF NOT EXISTS zip_photo_unavailable AFTER UPDATE OF state,gallery ON photos
        WHEN OLD.state IS NOT NEW.state OR OLD.gallery IS NOT NEW.gallery BEGIN
            INSERT INTO gallery_media_versions VALUES(OLD.gallery,1) ON CONFLICT(gallery) DO UPDATE SET version=version+1;
            INSERT INTO gallery_media_versions SELECT NEW.gallery,1 WHERE NEW.gallery!=OLD.gallery
                ON CONFLICT(gallery) DO UPDATE SET version=version+1;
        END;
        ''')
        c.execute("update jobs set state='error',error='Скачивание обновлено. Повторите запрос',reserved=0 where kind='archive' and state in ('queued','running')")
        c.execute("update jobs set reserved=0 where kind='archive'")
        # This directory was exclusively the retired ZIP cache. Preserve job and
        # ticket metadata so ready legacy tickets can be served as live streams.
        for cached in (ROOT/'archives').iterdir():
            if cached.is_file() and not cached.is_symlink():cached.unlink(missing_ok=True)
        c.execute('insert or ignore into stores(id,quota) values(?,?)',('local',6*GIB))
        if 'revision' not in {r[1] for r in c.execute('pragma table_info(photos)')}:
            c.execute("alter table photos add column revision text")
        columns={r[1] for r in c.execute('pragma table_info(galleries)')}
        if 'language' not in columns:c.execute("alter table galleries add column language text not null default 'auto'")
        for col in ('cover_config','layout_config'):
            if col not in columns:c.execute(f"alter table galleries add column {col} text not null default '{{}}'")
        c.execute('create table if not exists analyses(sha256 text primary key,result text,model text,created integer)')
        c.execute("update stores set quota=? where id='local' and quota=?",(6*GIB,9*GIB))
        if 'observed_used' not in [r[1] for r in c.execute('pragma table_info(stores)')]:c.execute('alter table stores add column observed_used integer not null default 0')
        if 'ftp' in STORES:c.execute('insert or ignore into stores(id,quota,reserve_percent) values(?,?,10)',('ftp',25_000_000_000))
        for k,v in [('title','Stillframe'),('signature','Фотографии вашей съёмки')]:
            c.execute('insert or ignore into settings values(?,?)',(k,v))
        c.execute("update settings set value='Stillframe' where key='title' and trim(value)=''")
def store(identifier):
    if identifier not in STORES: raise ValueError('Хранилище не подключено')
    return STORES[identifier]
def footprint(folder): return sum(p.stat().st_size for p in (ROOT/folder).glob('*') if p.is_file())
def local_usage():
    total=sum(p.stat().st_size for p in ROOT.rglob('*') if p.is_file())
    web=Path(os.environ.get('WEB_ROOT','/web'))
    if web.exists():total+=sum(p.stat().st_size for p in web.rglob('*') if p.is_file() and not p.is_symlink())
    return total

def reclaim(c, needed):
    # Only regenerable, inactive cache entries may be evicted. Never originals,
    # upload parts, SQLite files, or output belonging to running jobs.
    candidates=[]
    for directory in ('renders','archives'):
        for p in (ROOT/directory).glob('*'):
            if not p.is_file() or p.suffix=='.part':continue
            if directory=='archives':
                job=c.execute('select state from jobs where id=?',(p.name,)).fetchone()
                if job and job['state'] in ('running','queued'):continue
            if p.stat().st_atime>time.time()-1800:continue
            candidates.append(p)
    for p in sorted(candidates,key=lambda p:p.stat().st_atime):
        if p.parent.name=='archives':c.execute("update jobs set state='expired',reserved=0 where id=? and state='ready'",(p.name,))
        size=p.stat().st_size;p.unlink(missing_ok=True);needed-=size
        if needed<=0:break
def admit(c, amount, category='originals', store_id='local'):
    # The write transaction serializes reservations across all upload/job requests.
    pending=c.execute('select coalesce(sum(size-offset),0) from uploads').fetchone()[0]
    jobs=c.execute("select coalesce(sum(reserved),0) from jobs where state in ('queued','running')").fetchone()[0]
    jobs+=c.execute('select coalesce(sum(remaining),0) from zip_staging_reservations').fetchone()[0]
    # Leave working space for the worker to create previews of admitted uploads.
    working_space = 32 * 1024**2 if category == 'originals' else 0
    committed = pending + jobs + amount + working_space
    local_shortfall = local_usage() + committed - LOCAL_LIMIT
    disk_shortfall = RESERVE + committed - shutil.disk_usage(ROOT).free
    shortage = max(local_shortfall, disk_shortfall)
    if shortage > 0:
        reclaim(c, shortage)
    if local_usage() + committed > LOCAL_LIMIT:
        raise ValueError('Локальные данные Stillframe достигли лимита 6 ГиБ. Дождитесь освобождения кеша')
    if shutil.disk_usage(ROOT).free < RESERVE + committed:
        raise ValueError('Недостаточно свободного места: сохраняется резерв 6 ГиБ для сервера')
    if category=='originals':
        cfg=c.execute('select * from stores where id=? and enabled=1',(store_id,)).fetchone()
        if not cfg: raise ValueError('Хранилище недоступно')
        used=c.execute('select coalesce(sum(size),0) from photos where store_id=?',(store_id,)).fetchone()[0]
        reserved=c.execute('select coalesce(sum(u.size),0) from uploads u join galleries g on g.id=u.gallery where g.store_id=?',(store_id,)).fetchone()[0]
        used+=c.execute('select coalesce(sum(size),0) from retired_objects where store_id=?',(store_id,)).fetchone()[0]
        if max(used,cfg['observed_used'])+reserved+amount > cfg['quota']*(100-cfg['reserve_percent'])//100:
            raise ValueError('Превышена квота оригиналов')
init()
