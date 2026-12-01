"""Copies of geoBoundaries data kept in a deployment's data bucket or local cache.

A cloud host can find geoBoundaries unreachable, so a deployment reads outlines
from its data bucket first and asks the live service only for what was never
copied (``scripts/copy_boundaries.py`` populates the bucket). A local install
with no data bucket reads and populates a cache under ``paths.cache_dir()`` so
fetched outlines survive restarts and offline sessions.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import fsspec

from ai_almanac import paths
from ai_almanac.settings import settings

logger = logging.getLogger(__name__)

FOLDER = "boundaries"


def root_in(bucket: str) -> str:
    """Where the copies live in a data bucket."""
    return f"gs://{bucket}/{FOLDER}"


def deployment_root() -> str | None:
    """The copies this deployment reads, or None when it has no data bucket."""
    bucket = settings.gcs_data_bucket.strip()
    if settings.storage_backend.lower() != "gcs" or not bucket:
        return None
    return root_in(bucket)


def local_root() -> str:
    """Where a local install caches outlines fetched from geoBoundaries."""
    return str(paths.cache_dir() / FOLDER)


def countries_path(root: str) -> str:
    return f"{root}/countries.json"


def boundary_path(root: str, iso: str, boundary_type: str) -> str:
    return f"{root}/{iso}/{boundary_type}.json"


async def read(path: str) -> Any | None:
    """The JSON copied to ``path``. None when nothing was copied there or the copy
    cannot be read, so the caller asks the live service instead."""
    try:
        return await asyncio.to_thread(_read_file, path)
    except FileNotFoundError:
        return None
    except Exception as exc:
        logger.warning(
            "Could not read the boundary copy at %s: %s", _one_line(path), type(exc).__name__
        )
        return None


def _one_line(text: str) -> str:
    """A path as it may be logged: no line break can start a forged entry."""
    return text.replace("\r", "").replace("\n", "")


def write(path: str, value: Any) -> None:
    fs, location = fsspec.core.url_to_fs(path)
    fs.makedirs(fs._parent(location), exist_ok=True)
    with fs.open(location, "w") as file:
        json.dump(value, file)


async def write_cached(path: str, value: Any) -> None:
    """Store a fetched outline or country list on local disk; failure is non-fatal."""
    try:
        await asyncio.to_thread(_write_local_atomic, Path(path), value)
    except Exception as exc:
        logger.warning(
            "Could not cache boundary data at %s: %s", _one_line(path), type(exc).__name__
        )


def _write_local_atomic(target: Path, value: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _read_file(path: str) -> Any:
    with fsspec.open(path, "r") as file:
        return json.load(file)
