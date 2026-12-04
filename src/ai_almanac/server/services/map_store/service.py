"""A complete job's map stores: built on first read through the storage layer, then
served object by object, the same way on local disk and GCS.

Keys are ``{job_id}/derived/maps/{MAPS_VERSION}/raw/{model_id}/<zarr key>``. The
root group is written last, so its presence marks a complete store.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable
from typing import BinaryIO

from pydantic import BaseModel

from ..season_rainfall import open_season_dataset
from ..storage import get_storage
from .fields import raw_forecast_fields
from .variables import RAW_FORECAST_VARIABLES

MAPS_VERSION = "v1"
ROOT_MARKER = "zarr.json"
RAW_SOURCE = "raw"

OpenFile = Callable[[], BinaryIO | None]

# One build per store per process; concurrent first reads wait for it.
_builds: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


class MapSourceOut(BaseModel):
    model_id: str
    # Store root, relative to the API: ``{url}/zarr.json`` is its root group.
    url: str
    variables: list[str]


class MapSourcesOut(BaseModel):
    sources: list[MapSourceOut]


def raw_sources(job_id: str, model_ids: list[str]) -> MapSourcesOut:
    names = [variable.name for variable in RAW_FORECAST_VARIABLES]
    return MapSourcesOut(
        sources=[
            MapSourceOut(
                model_id=model_id,
                url=f"/jobs/{job_id}/maps/{MAPS_VERSION}/{RAW_SOURCE}/{model_id}",
                variables=names,
            )
            for model_id in model_ids
        ]
    )


def is_store_key(key: str) -> bool:
    """A relative key inside a store: no empty, current or parent segments."""
    return all(part not in ("", ".", "..") for part in key.split("/"))


def write_order(objects: dict[str, bytes]) -> list[str]:
    """Keys with the root group last: a store whose root exists is complete."""
    return sorted(objects, key=lambda key: key == ROOT_MARKER)


def _derived_name(model_id: str, key: str) -> str:
    return f"maps/{MAPS_VERSION}/{RAW_SOURCE}/{model_id}/{key}"


def build_raw_store(job_id: str, model_id: str, open_file: OpenFile) -> None:
    from .writer import store_objects  # zarr loads only when a store is built

    with open_season_dataset(open_file) as season:
        objects = store_objects(raw_forecast_fields(season))
    storage = get_storage()
    for key in write_order(objects):
        storage.write_derived(job_id, _derived_name(model_id, key), objects[key])


async def _ensure_raw_store(job_id: str, model_id: str, open_file: OpenFile) -> None:
    storage = get_storage()
    marker = _derived_name(model_id, ROOT_MARKER)
    lock = _builds.setdefault(f"{job_id}/{model_id}", asyncio.Lock())
    async with lock:
        if await asyncio.to_thread(storage.read_derived, job_id, marker) is None:
            await asyncio.to_thread(build_raw_store, job_id, model_id, open_file)


async def read_raw_store_object(
    job_id: str, model_id: str, open_file: OpenFile, key: str
) -> bytes | None:
    """One object of a model's store, building the store first if it does not exist yet."""
    await _ensure_raw_store(job_id, model_id, open_file)
    return await asyncio.to_thread(get_storage().read_derived, job_id, _derived_name(model_id, key))
