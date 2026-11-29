"""Private FTPS originals, bounded streaming and atomic publication."""
import ftplib, ssl, os, base64, io, threading, time, socket, select, errno
from pathlib import PurePosixPath

def close_socket(sock):
    if sock is None:return
    try:sock.shutdown(socket.SHUT_RDWR)
    except OSError:pass
    try:
        # A makefile reference can keep close() from interrupting a blocked read.
        descriptor=sock.detach()
        if descriptor>=0:socket.close(descriptor)
    except (OSError,AttributeError):sock.close()


class CancellableFTPS(ftplib.FTP_TLS):
    observer=None
    def tracked_socket(self,host,port,data=False):
        last=None
        for family,kind,protocol,_,address in socket.getaddrinfo(host,port,0,socket.SOCK_STREAM):
            conn=socket.socket(family,kind,protocol);conn.setblocking(False)
            if data:self.observer.sock=conn
            else:self.sock=conn
            try:
                self.observer.check_cancelled();result=conn.connect_ex(address)
                if result not in (0,errno.EINPROGRESS,errno.EWOULDBLOCK,errno.EALREADY):raise OSError(result,'FTPS connection failed')
                deadline=time.monotonic()+self.timeout
                while result:
                    self.observer.check_cancelled()
                    if time.monotonic()>=deadline:raise TimeoutError('FTPS connect timeout')
                    _,ready,errors=select.select([],[conn],[conn],.1)
                    if ready or errors:
                        result=conn.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR)
                        if result:raise OSError(result,'FTPS connection failed')
                conn.settimeout(self.timeout);return conn
            except OSError as exc:
                last=exc;conn.close();self.observer.check_cancelled()
        raise last or OSError('FTPS address unavailable')
    def connect(self,host='',port=0,timeout=None,source_address=None):
        if self.observer is None:return super().connect(host,port,timeout if timeout is not None else self.timeout,source_address)
        if host:self.host=host
        if port:self.port=port
        if timeout is not None:self.timeout=timeout
        self.sock=self.tracked_socket(self.host,self.port);self.af=self.sock.family
        self.file=self.sock.makefile('r',encoding=self.encoding);self.welcome=self.getresp();return self.welcome
    def auth(self):
        if self.observer is None:return super().auth()
        response=self.voidcmd('AUTH TLS')
        self.sock=self.context.wrap_socket(self.sock,server_hostname=self.host,do_handshake_on_connect=False)
        tls_operation(self.sock,self.sock.do_handshake,self.observer)
        self.file=self.sock.makefile('r',encoding=self.encoding);return response
    def ntransfercmd(self,cmd,rest=None):
        if self.observer is None:return super().ntransfercmd(cmd,rest)
        # This adapter uses passive FTPS only. Register both data TCP connect and
        # TLS handshake before blocking, so cancellation can interrupt either.
        host,port=self.makepasv();conn=self.tracked_socket(host,port,data=True)
        try:
            if rest is not None:self.sendcmd('REST %s'%rest)
            response=self.sendcmd(cmd)
            if response[:1]=='2':response=self.getresp()
            if response[:1]!='1':raise ftplib.error_reply(response)
            size=ftplib.parse150(response) if response[:3]=='150' else None
            if self._prot_p:
                conn=self.context.wrap_socket(conn,server_hostname=self.host,do_handshake_on_connect=False)
                self.observer.sock=conn;tls_operation(conn,conn.do_handshake,self.observer)
            return conn,size
        except BaseException:conn.close();raise


def tls_operation(sock,action,observer):
    timeout=sock.gettimeout();sock.setblocking(False);deadline=time.monotonic()+(timeout or 60)
    try:
        while True:
            observer.check_cancelled()
            try:return action()
            except (ssl.SSLWantReadError,ssl.SSLWantWriteError) as exc:
                if time.monotonic()>=deadline:raise TimeoutError('FTPS TLS timeout')
                read=[sock] if isinstance(exc,ssl.SSLWantReadError) else []
                select.select(read,[] if read else [sock],[sock],.1)
    finally:
        if sock.fileno()>=0:sock.settimeout(timeout)


class RemoteReader(io.RawIOBase):
    def __init__(self,ftp,sock,owner,key=None):
        self.ftp=ftp;self.sock=sock;self.stream=sock.makefile('rb') if sock else None;self.owner=owner;self.key=key
        self.eof=False;self.aborted=False
    def check_cancelled(self):
        if self.aborted:self.abort();raise ConnectionAbortedError('FTPS transfer cancelled')
    def ensure_open(self):
        self.check_cancelled()
        if self.stream is None:
            self.ftp=self.owner.connection(self);self.check_cancelled()
            self.ftp.voidcmd('TYPE I');self.sock=self.ftp.transfercmd('RETR '+self.key)
            self.check_cancelled();self.stream=self.sock.makefile('rb')
    def read(self,size=-1):
        if size==0:return b''
        try:self.ensure_open();data=self.stream.read(size)
        except BaseException:self.abort();raise
        if not data or size<0 or len(data)<size:self.eof=True
        return data
    def readable(self):return True
    def readinto(self,buffer):
        if not len(buffer):return 0
        try:self.ensure_open();count=self.stream.readinto(buffer)
        except BaseException:self.abort();raise
        if not count or count<len(buffer):self.eof=True
        return count
    def abort(self):
        self.aborted=True
        close_socket(self.sock);close_socket(getattr(self.ftp,'sock',None))
    def close(self):
        if self.closed:return
        healthy=False
        try:
            if self.aborted or not self.eof:self.abort()
            if self.stream:self.stream.close()
            if not self.aborted and self.ftp:
                if isinstance(self.sock,ssl.SSLSocket):tls_operation(self.sock,self.sock.unwrap,self).close()
                else:self.sock.unwrap().close()
                self.ftp.voidresp();healthy=True
        except Exception:self.abort();raise
        finally:
            if healthy:self.owner.release(self.ftp)
            elif self.ftp:self.ftp.close()
            super().close()

class FTPStorage:
    def __init__(self):self.pool=threading.local()
    def release(self,f):
        f.observer=None
        if f.sock:self.pool.connection=f;self.pool.last=time.monotonic()
    def close_idle(self):
        cached=getattr(self.pool,'connection',None);self.pool.connection=None
        if cached:cached.close()
    def connection(self,observer=None):
        cached=getattr(self.pool,'connection',None)
        if cached and cached.sock:
            self.pool.connection=None;cached.observer=observer
            if observer:observer.ftp=cached;observer.check_cancelled()
            if time.monotonic()-getattr(self.pool,'last',0)<10:return cached
            try:cached.voidcmd('NOOP');return cached
            except Exception:cached.close()
        certificate=os.environ.get('FTP_CERT_BASE64')
        if certificate:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname=False
            ctx.load_verify_locations(cadata=base64.b64decode(certificate).decode())
        else:
            ctx=ssl.create_default_context()
        f=CancellableFTPS(context=ctx,timeout=60);f.observer=observer
        if observer:observer.ftp=f;observer.check_cancelled()
        try:
            f.connect(os.environ['FTP_HOST'],21);f.login(os.environ['FTP_USER'],os.environ['FTP_PASSWORD']);f.prot_p();f.cwd('/gallery-originals');return f
        except BaseException:f.close();raise
    def key(self,key):
        p=PurePosixPath(key)
        if p.is_absolute() or '..' in p.parts or '\\' in key:raise ValueError('Invalid object key')
        return str(p)
    def write(self,key,source):
        key=self.key(key);f=self.connection()
        try:
            folder=str(PurePosixPath(key).parent)
            if folder!='.':
                try:f.mkd(folder)
                except ftplib.error_perm as exc:
                    if not str(exc).startswith('550'):raise
            f.storbinary('STOR '+key+'.part',source,1024*1024)
            f.rename(key+'.part',key)
        except Exception:
            try:f.delete(key+'.part')
            except Exception:pass
            f.close()
            raise
        finally:self.release(f)
    def read(self,key):
        # Return before connecting, so the ZIP producer can register this reader
        # for cancellation before TCP, TLS, login or RETR can block.
        return RemoteReader(None,None,self,self.key(key))
    def size(self,key):
        f=self.connection()
        try:f.voidcmd('TYPE I');return f.size(self.key(key))
        finally:self.release(f)
    def exists(self,key):
        try:return self.size(key) is not None
        except ftplib.error_perm:return False
    def delete(self,key):
        f=self.connection()
        try:
            try:f.delete(self.key(key))
            except ftplib.error_perm as exc:
                if not str(exc).startswith('550'):raise
        finally:self.release(f)
    def list(self):
        f=self.connection();result=[]
        def walk(path):
            for name,facts in list(f.mlsd(path)):
                if name in ('.','..'):continue
                key=(path+'/'+name).lstrip('./')
                if facts.get('type')=='dir':walk(key)
                elif facts.get('type')=='file':result.append(key)
        try:walk('')
        finally:self.release(f)
        return iter(result)
    def account_usage(self):
        f=self.connection();total=0
        def walk(path):
            nonlocal total
            for name,facts in list(f.mlsd(path)):
                if name in ('.','..'):continue
                key=(path.rstrip('/')+'/'+name)
                if facts.get('type')=='dir':walk(key)
                elif facts.get('type')=='file':total+=int(facts.get('size',0))
        try:f.cwd('/');walk('/')
        finally:
            f.cwd('/gallery-originals');self.release(f)
        return total
