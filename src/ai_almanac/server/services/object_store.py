"""Read data source files kept in cloud storage, from any install.

Sources may point at a gs:// or s3:// folder: a user's own bucket, the platform's
reference data, or a public archive such as AWS Open Data. Public buckets are read
anonymously; a bucket that needs credentials is read with whatever the install has
(the service account on Cloud Run, the user's own login on a laptop).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from fnmatch import fnmatch
from functools import cache
from pathlib import Path

from ai_almanac.server.services import netcdf
from ai_almanac.server.services.data_paths import CloudPath, parse_data_path

# Inspecting an archive needs its header and coordinates, so objects are read in
# ranged blocks of this size rather than whole.
_METADATA_BLOCK_BYTES = 2 * 2**20


def filesystem(scheme: str):
    """The fsspec filesystem for a cloud storage scheme."""
    if scheme == "gs":
        import gcsfs

        # Without credentials gcsfs falls back to anonymous access, which reads public buckets.
        return gcsfs.GCSFileSystem()
    if scheme == "s3":
        import s3fs

        return s3fs.S3FileSystem(anon=not _aws_credentials_available())
    raise ValueError(f"{scheme}:// is not a supported cloud storage scheme")


@cache
def _aws_credentials_available() -> bool:
    import botocore.session

    return botocore.session.get_session().get_credentials() is not None


def cloud_path(uri: str) -> CloudPath:
    path = parse_data_path(uri)
    if not isinstance(path, CloudPath):
        raise ValueError(f"{uri!r} is not a gs:// or s3:// URL")
    return path


def _object_key(path: CloudPath) -> str:
    return f"{path.bucket}/{path.key}".rstrip("/")


def list_files(path: CloudPath, glob: str) -> list[str]:
    """URIs of the objects under `path` whose names match `glob`."""
    fs = filesystem(path.scheme)
    folder, _, name_glob = glob.rpartition("/")
    if _has_wildcard(folder):
        matches = fs.glob(f"{_object_key(path)}/{glob}")
    else:
        matches = _matching_children(
            fs, "/".join(filter(None, [_object_key(path), folder])), name_glob
        )
    return [f"{path.scheme}://{match}" for match in sorted(matches)]


def _has_wildcard(text: str) -> bool:
    return any(char in text for char in "*?[")


def _matching_children(fs, folder: str, name_glob: str) -> list[str]:
    """Files directly in `folder` whose names match `name_glob`.

    Listing one folder stays fast in public archives with millions of objects
    beneath it, where a recursive glob would walk them all.
    """
    try:
        entries = fs.ls(folder, detail=True)
    except FileNotFoundError:
        return []
    return [
        entry["name"]
        for entry in entries
        if entry["type"] == "file" and fnmatch(entry["name"].rpartition("/")[2], name_glob)
    ]


def object_version(uri: str) -> tuple[int, float]:
    """An object's size and last-modified time in POSIX seconds, which change when it is replaced."""
    path = cloud_path(uri)
    fs, key = filesystem(path.scheme), _object_key(path)
    return int(fs.size(key)), fs.modified(key).timestamp()


@contextmanager
def open_nc_metadata(uri: str) -> Iterator:
    """Open a cloud NetCDF lazily, fetching only what is read from it."""
    path = cloud_path(uri)
    handle = filesystem(path.scheme).open(
        _object_key(path), "rb", block_size=_METADATA_BLOCK_BYTES, cache_type="blockcache"
    )
    with handle, netcdf.open_dataset(handle, engine="h5netcdf") as dataset:
        yield dataset


def download(uri: str, destination: Path) -> None:
    """Copy one object to a local file, replacing it only once the copy is complete."""
    path = cloud_path(uri)
    partial = destination.with_name(f".{destination.name}.partial")
    filesystem(path.scheme).get_file(_object_key(path), str(partial))
    partial.replace(destination)
