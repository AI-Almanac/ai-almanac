"""A stand-in for gcsfs and s3fs that serves local files as cloud objects.

Reads go through fsspec's `AbstractBufferedFile`, the same ranged, block-cached
machinery `gcsfs.GCSFile` uses, so tests see the access pattern production
does. Every byte fetched is counted, which lets tests assert how much of an
object a read actually pulled.
"""

from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from pathlib import Path

from fsspec.spec import AbstractBufferedFile, AbstractFileSystem

from ai_almanac.server.services.storage import GCSStorage


class RangeReadFileSystem(AbstractFileSystem):
    cachable = False

    def __init__(self, objects: dict[str, Path]) -> None:
        super().__init__()
        self.objects = objects
        self.bytes_fetched = 0
        self.requests = 0
        self.downloads: list[str] = []

    def glob(self, path, **kwargs):
        return sorted(fnmatch.filter(self.objects, path))

    def ls(self, path, detail=True, **kwargs):
        children = [key for key in self.objects if key.rpartition("/")[0] == path.rstrip("/")]
        if not children:
            raise FileNotFoundError(path)
        return [{"name": key, "type": "file"} for key in sorted(children)] if detail else children

    def modified(self, path):
        return datetime.fromtimestamp(self.objects[path].stat().st_mtime, tz=UTC)

    def size(self, path):
        return self.objects[path].stat().st_size

    def cat_file(self, path, start=None, end=None, **kwargs):
        return self.fetch(path, start or 0, end if end is not None else self.size(path))

    def fetch(self, path: str, start: int, end: int) -> bytes:
        with self.objects[path].open("rb") as file:
            file.seek(start)
            data = file.read(end - start)
        self.bytes_fetched += len(data)
        self.requests += 1
        return data

    def get_file(self, rpath, lpath, **kwargs):
        data = self.fetch(rpath, 0, self.size(rpath))
        Path(lpath).write_bytes(data)
        self.downloads.append(rpath)

    def _open(self, path, mode="rb", block_size=None, autocommit=True, cache_options=None, **kw):
        return _RangeReadFile(
            self,
            path,
            mode,
            block_size=block_size or "default",
            cache_options=cache_options,
            size=self.size(path),
            **kw,
        )


class _RangeReadFile(AbstractBufferedFile):
    def _fetch_range(self, start, end):
        return self.fs.fetch(self.path, start, end)


def cloud_objects_over(local_dir: Path, prefix: str) -> RangeReadFileSystem:
    """A filesystem whose objects under `prefix` (gs:// or s3://) are the files in `local_dir`."""
    base = prefix.partition("://")[2].rstrip("/")
    return RangeReadFileSystem({f"{base}/{p.name}": p for p in local_dir.iterdir() if p.is_file()})


def serve_cloud_objects(monkeypatch, local_dir: Path, prefix: str) -> RangeReadFileSystem:
    """Make data source reads of `prefix` return the files in `local_dir`."""
    from ai_almanac.server.services import object_store

    fs = cloud_objects_over(local_dir, prefix)
    monkeypatch.setattr(object_store, "filesystem", lambda scheme: fs)
    return fs


def gcs_storage_over(local_dir: Path, gcs_prefix: str) -> tuple[GCSStorage, RangeReadFileSystem]:
    """A real `GCSStorage` whose bucket objects are the files in `local_dir`."""
    fs = cloud_objects_over(local_dir, gcs_prefix)
    storage = GCSStorage("uploads", "outputs", "data", client=object())
    storage._fs = lambda: fs
    return storage, fs
