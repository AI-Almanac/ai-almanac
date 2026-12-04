"""Weekly rainfall totals from a raw forecast's season files, for the rainfall map.

A raw forecast (models, no blend) publishes one ``<model>_season_forecast.nc``
per model: daily rainfall ``tp`` in mm/day over time (issue date) x day (lead
day, ``day d = issue + d``) x lat x lon. The map shows one issue date at a time,
summed over lead weeks 1-4 (week 1 = issue + 1..7, week 4 = issue + 22..28),
matching the onset lead bins in ``web/src/lib/onset.ts``.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, BinaryIO

from pydantic import BaseModel

from .forecast_pipeline import lat_lon_names, season_output_name

if TYPE_CHECKING:
    import xarray as xr

LEAD_WEEKS: tuple[tuple[int, int], ...] = ((1, 7), (8, 14), (15, 21), (22, 28))
_DAYS_PER_WEEK = 7
_MM_DECIMALS = 1
_SEASON_SUFFIX = season_output_name("")
# Room for any regional grid at 0.25°; a bigger (global) grid is averaged into
# blocks so the payload and the map's cells stay small enough to draw.
MAX_MAP_CELLS = 40_000


class LeadWeek(BaseModel):
    week: int
    first_day: int
    last_day: int


class ModelRainfall(BaseModel):
    model_id: str
    lats: list[float]
    lons: list[float]
    # Rainfall totals in mm, weeks[week][lat][lon]; null where the model has no value.
    weeks: list[list[list[float | None]]]


class SeasonRainfallOut(BaseModel):
    issue_dates: list[str]
    issue_date: str | None
    lead_weeks: list[LeadWeek]
    models: list[ModelRainfall]


class UnknownIssueDate(ValueError):
    """The requested issue date is not one the forecast was issued on."""


class UnreadableSeasonFile(ValueError):
    """A season file is missing, or lacks the rainfall variable or its coordinates."""


EMPTY = SeasonRainfallOut(issue_dates=[], issue_date=None, lead_weeks=[], models=[])


def season_model_id(filename: str) -> str | None:
    """The model a published season file belongs to, or None for any other file."""
    if not filename.endswith(_SEASON_SUFFIX):
        return None
    return filename.removesuffix(_SEASON_SUFFIX) or None


def payload_name(issue_date: dt.date | None) -> str:
    return f"season_rainfall.{issue_date.isoformat() if issue_date else 'latest'}.v1.json"


def _issue_dates(tp: xr.DataArray) -> list[str]:
    import numpy as np

    return [str(d) for d in np.datetime_as_string(tp["time"].values, unit="D")]


def daily_rainfall(dataset: xr.Dataset) -> xr.DataArray:
    if "tp" not in dataset or not {"time", "day"} <= set(dataset["tp"].dims):
        raise UnreadableSeasonFile("The forecast's rainfall file is missing daily rainfall")
    return dataset["tp"]


def weekly_totals(daily: xr.DataArray) -> xr.DataArray:
    """Rainfall summed over each lead week; NaN where any of the week's days is missing,
    so a short rollout never passes off a partial week as a whole one."""
    import xarray as xr

    weeks = []
    for first, last in LEAD_WEEKS:
        window = daily.sel(day=slice(first, last))
        total = window.sum("day", min_count=1)
        weeks.append(total.where(window.count("day") == _DAYS_PER_WEEK))
    return xr.concat(weeks, dim="week")


def coarsened_for_map(field: xr.DataArray, lat: str, lon: str) -> xr.DataArray:
    """The field as is when its grid fits on the map, else averaged over square
    blocks of cells until it does, keeping the whole domain."""
    factor = math.ceil(math.sqrt(field.sizes[lat] * field.sizes[lon] / MAX_MAP_CELLS))
    if factor <= 1:
        return field
    blocks = {lat: min(factor, field.sizes[lat]), lon: min(factor, field.sizes[lon])}
    # Padding keeps the edge rows a block size does not divide; the mean skips the pad.
    return field.coarsen(blocks, boundary="pad").mean()


def _grid_values(field: xr.DataArray) -> list:
    import numpy as np

    values = np.round(field.values.astype(float), _MM_DECIMALS)
    return np.where(np.isnan(values), None, values).tolist()


def _model_rainfall(model_id: str, tp: xr.DataArray, issue_index: int) -> ModelRainfall:
    try:
        lat, lon = lat_lon_names(tp)
    except KeyError as exc:
        raise UnreadableSeasonFile(str(exc)) from exc
    totals = coarsened_for_map(weekly_totals(tp.isel(time=issue_index)), lat, lon)
    totals = totals.transpose("week", lat, lon)
    return ModelRainfall(
        model_id=model_id,
        lats=[float(v) for v in totals[lat].values],
        lons=[float(v) for v in totals[lon].values],
        weeks=_grid_values(totals),
    )


def season_rainfall(
    datasets: Mapping[str, xr.Dataset], issue_date: dt.date | None
) -> SeasonRainfallOut:
    """Each model's weekly rainfall on one issue date (the latest when none is named).

    Models issued on other dates (a different init cadence) are left out of that date.
    """
    rainfall = {model_id: daily_rainfall(ds) for model_id, ds in datasets.items()}
    dates_by_model = {model_id: _issue_dates(tp) for model_id, tp in rainfall.items()}
    all_dates = sorted({d for dates in dates_by_model.values() for d in dates})
    if not all_dates:
        return EMPTY
    chosen = issue_date.isoformat() if issue_date else all_dates[-1]
    if chosen not in all_dates:
        raise UnknownIssueDate(f"This forecast was not issued on {chosen}")
    return SeasonRainfallOut(
        issue_dates=all_dates,
        issue_date=chosen,
        lead_weeks=[
            LeadWeek(week=week, first_day=first, last_day=last)
            for week, (first, last) in enumerate(LEAD_WEEKS, start=1)
        ],
        models=[
            _model_rainfall(model_id, tp, dates_by_model[model_id].index(chosen))
            for model_id, tp in rainfall.items()
            if chosen in dates_by_model[model_id]
        ],
    )


@contextmanager
def open_season_dataset(open_file: Callable[[], BinaryIO | None]) -> Iterator[xr.Dataset]:
    """Open one listed season file, or raise UnreadableSeasonFile if it is gone or unreadable."""
    from . import netcdf

    handle = open_file()
    # Listed among the outputs but gone: refuse rather than store a map without it.
    if handle is None:
        raise UnreadableSeasonFile("The forecast's rainfall file is missing")
    with handle, ExitStack() as stack:
        try:
            dataset = stack.enter_context(netcdf.open_dataset(handle, engine="h5netcdf"))
        except (OSError, ValueError) as exc:
            raise UnreadableSeasonFile("The forecast's rainfall file could not be read") from exc
        yield dataset


def build_season_rainfall(
    season_files: Iterable[tuple[str, Callable[[], BinaryIO | None]]],
    issue_date: dt.date | None,
) -> bytes:
    """Open each ``(model_id, open_file)`` season file and serialise its weekly rainfall."""
    with ExitStack() as stack:
        datasets = {
            model_id: stack.enter_context(open_season_dataset(open_file))
            for model_id, open_file in season_files
        }
        return json.dumps(season_rainfall(datasets, issue_date).model_dump()).encode()
