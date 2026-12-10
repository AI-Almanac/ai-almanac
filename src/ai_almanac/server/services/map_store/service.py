"""A complete job's map stores: built once its outputs are published (or on first
read, if that build has not run), then served object by object, the same way on
local disk and GCS.

Keys are ``{job_id}/derived/maps/{MAPS_VERSION}/{source}/{name}/<zarr key>``: a raw
forecast's stores are named by model, onset stores by forecast view. The root
group is written last, so its presence marks a complete store.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import BinaryIO, Literal

from ai_almanac_tools.maps.fields import raw_forecast_fields
from ai_almanac_tools.maps.store import ROOT_MARKER, store_prefix, write_order
from ai_almanac_tools.maps.variables import ONSET_CHANCE, RAW_FORECAST_VARIABLES
from pydantic import BaseModel

from ..blend_forecast import ForecastModel, ForecastResolution, ForecastView, parse_blend_forecast
from ..season_rainfall import UnreadableSeasonFile, open_season_dataset
from ..storage import get_storage
from .fields import IrregularGrid, onset_fields

# A season is read whole when the server builds its store, so the server only
# builds regional ones (a few regional seasons' worth of values). The forecast
# containers build a global season's store when they assemble it.
SERVER_BUILD_MAX_VALUES = 100_000_000

logger = logging.getLogger(__name__)

OpenFile = Callable[[], BinaryIO | None]
ReadText = Callable[[], str | None]
# Runs in a worker thread; returns every object of the store, key -> bytes.
BuildStore = Callable[[], dict[str, bytes]]
# Finds how to build a store, or None when the job has no such store. Only awaited
# when the store has to be built, so a complete store's reads skip the job's outputs.
FindBuild = Callable[[], Awaitable[BuildStore | None]]

# One build per store per process; concurrent first reads wait for it.
_builds: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
# Stores known complete in this process, so their reads skip the lock and root check.
_complete: set[str] = set()


class UnreadableForecast(ValueError):
    """The output a store is built from is missing or cannot be parsed."""


class NoGriddedMap(LookupError):
    """The source's points do not sit on a regular grid, so it has no map store."""


class NoMapStore(LookupError):
    """The job has no output this store would be built from."""


@dataclass(frozen=True)
class StoreRef:
    source: Literal["raw", "onset"]
    name: str

    @property
    def prefix(self) -> str:
        return store_prefix(self.source, self.name)

    def url(self, job_id: str) -> str:
        return f"/jobs/{job_id}/{self.prefix}"

    def derived_name(self, key: str) -> str:
        return f"{self.prefix}/{key}"

    @property
    def ungridded_marker(self) -> str:
        """Written once a source proves not to be gridded, so it is never rebuilt."""
        return store_prefix("ungridded", f"{self.source}/{self.name}")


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


_KEY_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")


def is_store_key(key: str) -> bool:
    """A relative key inside a store: plain name segments only, so no empty, current
    or parent segment and nothing storage would refuse (control bytes, say)."""
    return all(_KEY_SEGMENT.fullmatch(part) for part in key.split("/"))


def raw_store_objects(open_file: OpenFile) -> BuildStore:
    def build() -> dict[str, bytes]:
        # zarr loads only when a store is built
        from ai_almanac_tools.maps.writer import store_objects

        with open_season_dataset(open_file) as season:
            refuse_seasons_too_large_to_build_here(season)
            return store_objects(raw_forecast_fields(season))

    return build


def refuse_seasons_too_large_to_build_here(season) -> None:
    if "tp" in season and math.prod(season["tp"].shape) > SERVER_BUILD_MAX_VALUES:
        raise UnreadableForecast("This forecast's map isn't available.")


def onset_store_objects(read_text: ReadText, view: ForecastView) -> BuildStore:
    def build() -> dict[str, bytes]:
        from ai_almanac_tools.maps.writer import store_objects

        text = read_text()
        if not text:
            raise UnreadableForecast("The forecast's onset probabilities are missing")
        return store_objects(
            onset_fields(parse_blend_forecast(text, view.columns), view.resolution)
        )

    return build


_UNREADABLE = "The forecast's outputs could not be turned into a map"


def _built(ref: StoreRef, build: BuildStore) -> dict[str, bytes]:
    """The store's objects; any failure but an uneven grid is one opaque sentence."""
    try:
        return build()
    except (IrregularGrid, UnreadableForecast, UnreadableSeasonFile):
        raise
    except (ValueError, KeyError, OSError) as exc:
        logger.warning("Building map store %s failed", ref.prefix, exc_info=True)
        raise UnreadableForecast(_UNREADABLE) from exc


def _write_store(job_id: str, ref: StoreRef, build: BuildStore) -> None:
    storage = get_storage()
    try:
        objects = _built(ref, build)
    except IrregularGrid as exc:
        storage.write_derived(job_id, ref.ungridded_marker, str(exc).encode())
        raise NoGriddedMap(str(exc)) from exc
    for key in write_order(objects):
        storage.write_derived(job_id, ref.derived_name(key), objects[key])


async def _exists(job_id: str, name: str) -> bool:
    return await asyncio.to_thread(get_storage().read_derived, job_id, name) is not None


async def is_ungridded(job_id: str, ref: StoreRef) -> bool:
    return await _exists(job_id, ref.ungridded_marker)


async def ensure_store(job_id: str, ref: StoreRef, find_build: FindBuild) -> None:
    """Build the store unless it is complete; one build per store per process."""
    key = f"{job_id}/{ref.prefix}"
    if key in _complete:
        return
    lock = _builds.setdefault(key, asyncio.Lock())
    async with lock:
        if not await _exists(job_id, ref.derived_name(ROOT_MARKER)):
            if await is_ungridded(job_id, ref):
                raise NoGriddedMap("This forecast's areas are not on a regular grid")
            build = await find_build()
            if build is None:
                raise NoMapStore(f"This job has no {ref.prefix} map")
            await asyncio.to_thread(_write_store, job_id, ref, build)
        _complete.add(key)


async def read_store_object(
    job_id: str, ref: StoreRef, find_build: FindBuild, key: str
) -> bytes | None:
    """One object of a store, building the store first if it does not exist yet."""
    await ensure_store(job_id, ref, find_build)
    return await asyncio.to_thread(get_storage().read_derived, job_id, ref.derived_name(key))
