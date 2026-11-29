"""Original storage boundary. No application consumer may bypass this interface."""
from pathlib import Path
from typing import Protocol, BinaryIO, Iterable
import shutil

class Storage(Protocol):
    def write(self, key: str, source: BinaryIO): ...
    def read(self, key: str) -> BinaryIO: ...
    def size(self, key: str) -> int: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str): ...
    def list(self) -> Iterable[str]: ...

class LocalStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
    def path(self, key):
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root) or p == self.root:
            raise ValueError('Invalid object key')
        return p
    def write(self, key, source):
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.part')
        with tmp.open('wb') as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
        tmp.replace(p)
    def read(self, key): return self.path(key).open('rb')
    def size(self, key): return self.path(key).stat().st_size
    def exists(self, key): return self.path(key).is_file()
    def delete(self, key): self.path(key).unlink(missing_ok=True)
    def list(self):
        return (str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file())
