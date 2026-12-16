"""Check the selected places against the common coordinates before starting a benchmark."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from functools import lru_cache

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import data_sources
from .data_paths import CloudPath
from .focus_area import (
    CellCoverage,
    FocusArea,
    OutlineError,
    area_indices,
    canonical_longitudes,
    cell_coverage,
    grid_coordinates,
)

logger = logging.getLogger(__name__)


class BenchmarkCoverageRequest(BaseModel):
    dataset_id: str
    model_ids: list[str] = Field(min_length=1)
    focus_area: FocusArea
    region: str | None = None


def _read_grid(files: data_sources.SourceFiles) -> tuple[np.ndarray, np.ndarray]:
    matches = files.list_files()
    if not matches:
        raise ValueError("No files match the registered pattern")
    with data_sources.open_source_file(matches[0]) as sample:
        lat, lon = grid_coordinates(sample)
    return lat, canonical_longitudes(lon)


@lru_cache(maxsize=32)
def _preview_grid(
    files: data_sources.SourceFiles, source_id: str, updated_at: str, minute: int
) -> tuple[np.ndarray, np.ndarray]:
    """Reuse a cloud grid during area edits. Submission always reads the current files."""
    return _read_grid(files)


def _source_grid(source: dict, *, preview: bool = False) -> tuple[np.ndarray, np.ndarray]:
    files = data_sources.SourceFiles.from_source(source)
    if preview and isinstance(files.path, CloudPath):
        return _preview_grid(files, source["id"], source["updated_at"], int(time.monotonic() // 60))
    return _read_grid(files)


class _MisalignedGrid(ValueError):
    pass


def common_cells(
    area: FocusArea, sources: Sequence[dict], *, preview: bool = False
) -> CellCoverage:
    """Use actual centres, including shifted, descending and irregular grids."""
    obs_lat, obs_lon = _source_grid(sources[0], preview=preview)
    lat, lon = obs_lat, obs_lon
    for source in sources[1:]:
        other_lat, other_lon = _source_grid(source, preview=preview)
        aligned_lat = np.isin(other_lat, obs_lat)
        aligned_lon = np.isin(other_lon, obs_lon)
        if not (aligned_lat.all() and aligned_lon.all()):
            for indices in area_indices(area, other_lat, other_lon).values():
                rows, cols = np.divmod(indices, other_lon.size)
                if not (aligned_lat[rows].all() and aligned_lon[cols].all()):
                    raise _MisalignedGrid(
                        "Model grid cells in the study area do not match the observation grid. "
                        "Select data with the same grid cell centres."
                    )
        lat = lat[np.isin(lat, other_lat)]
        lon = lon[np.isin(lon, other_lon)]
    return cell_coverage(area_indices(area, lat, lon))


async def check_coverage(
    area: FocusArea, sources: Sequence[dict], *, preview: bool = False
) -> CellCoverage:
    try:
        return await asyncio.to_thread(common_cells, area, sources, preview=preview)
    except (_MisalignedGrid, OutlineError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError) as exc:
        logger.warning("Invalid benchmark grid or source", exc_info=True)
        raise HTTPException(
            status_code=422,
            detail="Could not read the selected grids. Check the data sources and try again.",
        ) from exc
    except Exception as exc:
        logger.exception("Benchmark grid check unavailable")
        raise HTTPException(
            status_code=503, detail="Could not reach the selected data sources. Try again shortly."
        ) from exc
