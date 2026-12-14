"""Which map stores a job's published outputs make.

The map routes and the build after publication (``map_builds``) read the same
list, so a store is built from the same output whichever comes first.
"""

from __future__ import annotations

from functools import partial

from ai_almanac.settings import settings

from ..artifacts import list_job_artifacts
from ..blend_forecast import ForecastView, offered_views
from ..season_rainfall import season_model_id
from ..storage import get_storage
from .service import (
    BuildStore,
    OpenFile,
    StoreRef,
    onset_store,
    onset_store_objects,
    raw_store,
    raw_store_objects,
)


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
