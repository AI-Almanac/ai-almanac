"""Which map stores a job's published outputs make, and building them all ahead of
the first view once those outputs are published.

The map routes and the build after publication read the same list, so a store is
built from the same output whichever comes first; the routes stay the fallback
when the build after publication never ran (an instance restart, say).
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial

from ai_almanac.settings import settings

from ..artifacts import list_job_artifacts
from ..blend_forecast import ForecastView, offered_views
from ..season_rainfall import UnreadableSeasonFile, season_model_id
from ..storage import get_storage
from .service import (
    BuildStore,
    NoGriddedMap,
    OpenFile,
    StoreRef,
    UnreadableForecast,
    ensure_store,
    onset_store,
    onset_store_objects,
    raw_store,
    raw_store_objects,
)

logger = logging.getLogger(__name__)

# Builds started after publication; held so they are not collected mid-run.
_running: set[asyncio.Task[None]] = set()
# Each build holds a season in memory; one at a time leaves room for the requests
# the instance is serving.
_one_build_at_a_time = asyncio.Semaphore(1)


def season_files(job_id: str, artifacts: list[dict]) -> list[tuple[str, OpenFile]]:
    """Each ``(model_id, open_file)`` season file a raw forecast published."""
    storage = get_storage()
    return [
        (model_id, partial(storage.open_result, job_id, a["kind"], a["filename"]))
        for a in artifacts
        if (model_id := season_model_id(a["filename"]))
    ]


def forecast_views(artifacts: list[dict]) -> list[ForecastView]:
    """The onset forecast views a blend's outputs offer."""
    filenames = (a["filename"] for a in artifacts)
    return offered_views(filenames, day_level_enabled=settings.enable_day_level_blend)


def _onset_build(job_id: str, artifacts: list[dict], view: ForecastView) -> BuildStore:
    artifact = next(a for a in artifacts if a["filename"] == view.source_filename)
    read_text = partial(
        get_storage().read_result_text, job_id, artifact["kind"], artifact["filename"]
    )
    return onset_store_objects(read_text, view)


async def job_stores(job_id: str) -> dict[StoreRef, BuildStore]:
    """Every map store the job's published outputs make, and how to build each."""
    artifacts = await list_job_artifacts(job_id)
    raw = {
        raw_store(model_id): raw_store_objects(open_file)
        for model_id, open_file in season_files(job_id, artifacts)
    }
    onset = {
        onset_store(view): _onset_build(job_id, artifacts, view)
        for view in forecast_views(artifacts)
    }
    return raw | onset


async def find_build(job_id: str, ref: StoreRef) -> BuildStore | None:
    return (await job_stores(job_id)).get(ref)


async def build_job_stores(job_id: str) -> None:
    """Build each of the job's stores that is not built yet. A store that cannot be
    built is left for its first read, which reports why."""
    for ref, build in (await job_stores(job_id)).items():
        try:
            await ensure_store(job_id, ref, partial(_found, build))
        except (NoGriddedMap, UnreadableForecast, UnreadableSeasonFile) as exc:
            logger.info("Map store %s for job %s was not built: %s", ref.prefix, job_id, exc)


async def _found(build: BuildStore) -> BuildStore:
    return build


def start_building(job_id: str) -> None:
    """Build the job's stores in the background, so publication never waits on them."""
    task = asyncio.create_task(_build_quietly(job_id))
    _running.add(task)
    task.add_done_callback(_running.discard)


async def _build_quietly(job_id: str) -> None:
    try:
        async with _one_build_at_a_time:
            await build_job_stores(job_id)
    except Exception:  # noqa: BLE001 — a failed early build only means the first read builds
        logger.warning("Building map stores for job %s failed", job_id, exc_info=True)
