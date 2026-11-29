"""One bounded preparation, then hand its existing producer to the HTTP download."""
import threading,time
from fastapi import HTTPException
from core import now

PREPARATION_IDLE=120
_active=None
_guard=threading.Lock()


def public_error(error):
    if isinstance(error,HTTPException):return str(error.detail or 'Доступ к галерее изменился')
    if isinstance(error,ValueError):return str(error)
    return 'Не удалось получить фотографии из хранилища. Повторите подготовку позже'


class Preparation:
    def __init__(self,token,response,expires):
        self.token=token;self.response=response;self.expires=expires
        self.claimed=False;self.closed=False;self.error=None;self.lock=threading.RLock();self.last_seen=time.monotonic()
        response.pump.start()
        threading.Thread(target=self.watch,name='zip-prepare-watch',daemon=True).start()

    def close(self):
        with self.lock:
            if self.closed:return
            self.closed=True
        self.response.pump.abort();self.response.pump.join()
        if self.response.pump.thread.is_alive():
            def release():self.response.pump.join(None);self.response.slot.close()
            threading.Thread(target=release,daemon=True).start()
        else:self.response.slot.close()

    def watch(self):
        while True:
            with self.lock:
                if self.claimed or self.closed:return
            try:
                if time.monotonic()-self.last_seen>PREPARATION_IDLE:raise ValueError('Подготовка остановлена: окно скачивания закрыто')
                if now()>=self.expires:raise ValueError('Срок подготовки истёк. Запустите скачивание ещё раз')
                self.response.pump.check(None)
                if self.response.pump.error:raise self.response.pump.error
            except Exception as exc:
                with self.lock:
                    if self.closed:return
                    self.error=public_error(exc)
                self.close();return
            time.sleep(.25)

    def status(self):
        self.last_seen=time.monotonic()
        pump=self.response.pump
        if self.error:return {'state':'error','detail':self.error}
        if self.closed:return {'state':'cancelled'}
        if pump.error:
            self.error=public_error(pump.error);self.close()
            return {'state':'error','detail':self.error}
        if self.claimed:return {'state':'downloading'}
        stager=pump.stager
        return {'state':'ready' if pump.ready.is_set() else 'preparing','prepared':stager.files_ready if stager else 0}

    def claim(self):
        with self.lock:
            state=self.status()['state']
            if state=='error':raise HTTPException(503,self.status().get('detail'))
            if state=='cancelled':raise HTTPException(410,'Подготовка отменена')
            if state!='ready':raise HTTPException(409,'Фотографии ещё подготавливаются' if state=='preparing' else 'Скачивание уже началось')
            self.response.pump.check(None)
            self.claimed=True
            return self.response


def start(token,response,expires):
    global _active
    with _guard:
        _active=Preparation(token,response,expires)
    return _active


def get(token):
    with _guard:
        return _active if _active and _active.token==token else None
