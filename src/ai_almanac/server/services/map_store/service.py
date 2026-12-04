"""A complete job's map stores: built on first read through the storage layer, then
served object by object, the same way on local disk and GCS.

Keys are ``{job_id}/derived/maps/{MAPS_VERSION}/{source}/{name}/<zarr key>``: a raw
forecast's stores are named by model, onset stores by forecast view. The root
group is written last, so its presence marks a complete store.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO, Literal

from pydantic import BaseModel

from ..blend_forecast import ForecastModel, ForecastResolution, ForecastView, parse_blend_forecast
from ..season_rainfall import open_season_dataset
from ..storage import get_storage
from .fields import onset_fields, raw_forecast_fields
from .variables import ONSET_CHANCE, RAW_FORECAST_VARIABLES

MAPS_VERSION = "v1"
ROOT_MARKER = "zarr.json"

OpenFile = Callable[[], BinaryIO | None]
ReadText = Callable[[], str | None]
# Runs in a worker thread; returns every object of the store, key -> bytes.
BuildStore = Callable[[], dict[str, bytes]]

# One build per store per process; concurrent first reads wait for it.
_builds: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


class UnreadableForecast(ValueError):
    """The output a store is built from is missing or cannot be parsed."""


@dataclass(frozen=True)
class StoreRef:
    source: Literal["raw", "onset"]
    name: str

    @property
    def prefix(self) -> str:
        return f"maps/{MAPS_VERSION}/{self.source}/{self.name}"

    def url(self, job_id: str) -> str:
        return f"/jobs/{job_id}/{self.prefix}"

    def derived_name(self, key: str) -> str:
        return f"{self.prefix}/{key}"


def raw_store(model_id: str) -> StoreRef:
    return StoreRef("raw", model_id)


def onset_store(view: ForecastView) -> StoreRef:
    return StoreRef("onset", f"{view.model}/{view.resolution}")


class RawMapSourceOut(BaseModel):
    model_id: str
    # Store root, relative to the API: ``{url}/zarr.json`` is its root group.
    url: str
    variables: list[str]


class OnsetMapSourceOut(BaseModel):
    model: ForecastModel
    resolution: ForecastResolution
    url: str
    variables: list[str]


class MapSourcesOut(BaseModel):
    raw: list[RawMapSourceOut]
    onset: list[OnsetMapSourceOut]


def map_sources(job_id: str, model_ids: list[str], views: list[ForecastView]) -> MapSourcesOut:
    raw_names = [variable.name for variable in RAW_FORECAST_VARIABLES]
    return MapSourcesOut(
        raw=[
            RawMapSourceOut(
                model_id=model_id, url=raw_store(model_id).url(job_id), variables=raw_names
            )
            for model_id in model_ids
        ],
        onset=[
            OnsetMapSourceOut(
                model=view.model,
                resolution=view.resolution,
                url=onset_store(view).url(job_id),
                variables=[ONSET_CHANCE[view.resolution].name],
            )
            for view in views
        ],
    )


def is_store_key(key: str) -> bool:
    """A relative key inside a store: no empty, current or parent segments."""
    return all(part not in ("", ".", "..") for part in key.split("/"))


def write_order(objects: dict[str, bytes]) -> list[str]:
    """Keys with the root group last: a store whose root exists is complete."""
    return sorted(objects, key=lambda key: key == ROOT_MARKER)


def raw_store_objects(open_file: OpenFile) -> BuildStore:
    def build() -> dict[str, bytes]:
        from .writer import store_objects  # zarr loads only when a store is built

        with open_season_dataset(open_file) as season:
            return store_objects(raw_forecast_fields(season))

    return build


def onset_store_objects(read_text: ReadText, view: ForecastView) -> BuildStore:
    def build() -> dict[str, bytes]:
        from .writer import store_objects

        text = read_text()
        if not text:
            raise UnreadableForecast("The forecast's onset probabilities are missing")
        return store_objects(
            onset_fields(parse_blend_forecast(text, view.columns), view.resolution)
        )

    return build


def _write_store(job_id: str, ref: StoreRef, build: BuildStore) -> None:
    objects = build()
    storage = get_storage()
    for key in write_order(objects):
        storage.write_derived(job_id, ref.derived_name(key), objects[key])


async def _ensure_store(job_id: str, ref: StoreRef, build: BuildStore) -> None:
    storage = get_storage()
    lock = _builds.setdefault(f"{job_id}/{ref.prefix}", asyncio.Lock())
    async with lock:
        if (
            await asyncio.to_thread(storage.read_derived, job_id, ref.derived_name(ROOT_MARKER))
            is None
        ):
            await asyncio.to_thread(_write_store, job_id, ref, build)


async def read_store_object(
    job_id: str, ref: StoreRef, build: BuildStore, key: str
) -> bytes | None:
    """One object of a store, building the store first if it does not exist yet."""
    await _ensure_store(job_id, ref, build)
    return await asyncio.to_thread(get_storage().read_derived, job_id, ref.derived_name(key))
