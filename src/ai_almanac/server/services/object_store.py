"""Read data source files kept in cloud storage, from any install.

Sources may point at a gs:// or s3:// folder: a user's own bucket, the platform's
reference data, or a public archive such as AWS Open Data. Public buckets are read
anonymously; a bucket that needs credentials is read with whatever the install has
(the service account for gs:// on Cloud Run, the user's own login on a laptop). A shared
deployment reads s3:// buckets only anonymously.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from fnmatch import fnmatch
from functools import cache
from pathlib import Path

from ai_almanac.server.services import netcdf
from ai_almanac.server.services.data_paths import GLOB_CHARACTERS, CloudPath
from ai_almanac.settings import settings

# Inspecting an archive needs its header and coordinates, so objects are read in
# ranged blocks of this size rather than whole.
_METADATA_BLOCK_BYTES = 2 * 2**20


def filesystem(scheme: str):
    """The fsspec filesystem for a cloud storage scheme."""
    if scheme == "gs":
        import gcsfs

        # Without credentials gcsfs falls back to anonymous access, which reads public buckets.
        if os.environ.get("ALMANAC_GOOGLE_AUDIENCE"):
            from ai_almanac.server.services.aws_identity import google_credentials

            return gcsfs.GCSFileSystem(
                project=os.environ["GOOGLE_CLOUD_PROJECT"], token=google_credentials()
            )
        return gcsfs.GCSFileSystem()
    if scheme == "s3":
        import s3fs

        return s3fs.S3FileSystem(anon=_reads_s3_anonymously())
    raise ValueError(f"{scheme}:// is not a supported cloud storage scheme")


def _reads_s3_anonymously() -> bool:
    """A shared deployment reads only public buckets, so no user borrows credentials the server
    may hold; a personal install uses its own AWS login when there is one."""
    return settings.deployment_mode == "shared" or not _aws_credentials_available()


@cache
def _aws_credentials_available() -> bool:
    import botocore.session

    return botocore.session.get_session().get_credentials() is not None


def _object_key(path: CloudPath) -> str:
    return f"{path.bucket}/{path.key}".rstrip("/")


def list_files(path: CloudPath, glob: str) -> list[CloudPath]:
    """The objects under `path` whose names match `glob`."""
    fs = filesystem(path.scheme)
    folder, _, name_glob = glob.rpartition("/")
    if GLOB_CHARACTERS & set(folder):
        matches = fs.glob(f"{_object_key(path)}/{glob}")
    else:
        matches = _matching_children(
            fs, "/".join(filter(None, [_object_key(path), folder])), name_glob
        )
    return [_listed_object(path.scheme, match) for match in sorted(matches)]


def _listed_object(scheme: str, listed: str) -> CloudPath:
    bucket, _, key = listed.partition("/")
    return CloudPath(scheme=scheme, bucket=bucket, key=key)


def _matching_children(fs, folder: str, name_glob: str) -> list[str]:
    """Files directly in `folder` whose names match `name_glob`.

    Listing one folder stays fast in public archives with millions of objects
    beneath it, where a recursive glob would walk them all. The listing is fetched
    afresh, so files added since the last look are seen.
    """
    try:
        entries = fs.ls(folder, detail=True, refresh=True)
    except FileNotFoundError:
        return []
    return [
        entry["name"]
        for entry in entries
        if entry["type"] == "file" and fnmatch(entry["name"].rpartition("/")[2], name_glob)
    ]


def object_version(path: CloudPath) -> tuple[int, float]:
    """An object's size and last-modified time in POSIX seconds, which change when it is replaced."""
    fs, key = filesystem(path.scheme), _object_key(path)
    return int(fs.size(key)), fs.modified(key).timestamp()


@contextmanager
def open_nc_metadata(path: CloudPath) -> Iterator:
    """Open a cloud NetCDF lazily, fetching only what is read from it."""
    handle = filesystem(path.scheme).open(
        _object_key(path), "rb", block_size=_METADATA_BLOCK_BYTES, cache_type="blockcache"
    )
    with handle, netcdf.open_dataset(handle, engine="h5netcdf") as dataset:
        yield dataset


def download(path: CloudPath, destination: Path) -> None:
    """Copy one object to a local file, replacing it only once the copy is complete."""
    # Each download gets its own partial file, so concurrent runs copying the same
    # object never write into, or publish, one another's half-written copy.
    handle, partial_name = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.")
    os.close(handle)
    partial = Path(partial_name)
    try:
        filesystem(path.scheme).get_file(_object_key(path), str(partial))
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)
