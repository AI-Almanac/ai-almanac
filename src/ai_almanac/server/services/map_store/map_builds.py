"""Building a job's map stores in the background once its outputs are published,
so the first view reads a finished store. The map routes stay the fallback when
this build never ran (an instance restart, say).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from functools import partial

from ..season_rainfall import UnreadableSeasonFile
from .job_stores import job_stores
from .service import BuildStore, NoGriddedMap, UnreadableForecast, ensure_store

logger = logging.getLogger(__name__)

# Each build holds a season in memory; one at a time leaves room for the requests
# the instance is serving.
_one_build_at_a_time = asyncio.Semaphore(1)


@dataclass(eq=False)
class _Build:
    job_id: str
    started: bool = False
    task: asyncio.Task[None] = field(init=False)


# Builds started after publication; held so they are not collected mid-run.
_running: set[_Build] = set()


async def build_job_stores(job_id: str) -> None:
    """Build each of the job's stores that is not built yet. A store that fails is
    left for its first read, which reports why; the others are still built."""
    for ref, build in (await job_stores(job_id)).items():
        try:
            await ensure_store(job_id, ref, partial(_found, build))
        except (NoGriddedMap, UnreadableForecast, UnreadableSeasonFile) as exc:
            logger.info("Map store %s for job %s was not built: %s", ref.prefix, job_id, exc)
        except Exception:  # noqa: BLE001 — a failed early build only means the first read builds
            logger.warning(
                "Building map store %s for job %s failed", ref.prefix, job_id, exc_info=True
            )


async def _found(build: BuildStore) -> BuildStore:
    return build


def start_building(job_id: str) -> None:
    """Build the job's stores in the background, so publication never waits on them."""
    build = _Build(job_id)
    build.task = asyncio.create_task(_build_when_free(build))
    _running.add(build)
    build.task.add_done_callback(lambda _: _running.discard(build))


async def _build_when_free(build: _Build) -> None:
    async with _one_build_at_a_time:
        build.started = True
        await build_job_stores(build.job_id)


async def stop_building(job_id: str) -> None:
    """Drop the job's queued builds and wait out a running one, so nothing writes
    the job's maps after its files are removed."""
    builds = [b for b in _running if b.job_id == job_id]
    for build in builds:
        if not build.started:
            build.task.cancel()
    await asyncio.gather(*(b.task for b in builds), return_exceptions=True)


async def finish_building() -> None:
    """Wait for every build started so far."""
    await asyncio.gather(*(b.task for b in list(_running)), return_exceptions=True)
