"""Check the selected places against the common coordinates before starting a benchmark."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import data_sources
from .focus_area import (
    CellCoverage,
    FocusArea,
    area_indices,
    cell_coverage,
    grid_coordinates,
    longitudes_from,
)

logger = logging.getLogger(__name__)


class BenchmarkCoverageRequest(BaseModel):
    dataset_id: str
    model_ids: list[str] = Field(min_length=1)
    focus_area: FocusArea
    region: str | None = None


def _source_grid(source: dict) -> tuple[np.ndarray, np.ndarray]:
    files = data_sources.list_source_files(source)
    if not files:
        raise ValueError("No files match the registered pattern")
    with data_sources.open_source_file(files[0]) as sample:
        lat, lon = grid_coordinates(sample)
    return lat, longitudes_from(lon, -180.0)


def common_cells(area: FocusArea, sources: Sequence[dict]) -> CellCoverage:
    """Use actual centres, including shifted, descending and irregular grids."""
    lat, lon = _source_grid(sources[0])
    for source in sources[1:]:
        other_lat, other_lon = _source_grid(source)
        lat = lat[np.isin(lat.round(6), other_lat.round(6))]
        lon = lon[np.isin(lon.round(6), other_lon.round(6))]
    return cell_coverage(area_indices(area, lat, lon))


async def check_coverage(area: FocusArea, sources: Sequence[dict]) -> CellCoverage:
    try:
        return await asyncio.to_thread(common_cells, area, sources)
    except Exception as exc:
        logger.exception("Unable to check the benchmark grid")
        raise HTTPException(
            status_code=422,
            detail="Could not read the selected grids. Check the data sources and try again.",
        ) from exc
