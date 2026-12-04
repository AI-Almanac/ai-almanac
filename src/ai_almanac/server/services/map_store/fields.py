"""Forecast outputs parsed into the fields a map store holds.

Adapters here are the only code that knows a source's file layout. Each returns
a ``FieldSet``: one regular, ascending lat/lon grid shared by every field, with
fields shaped ``time x step x lat x lon`` in physical units (NaN where missing).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from ..forecast_pipeline import lat_lon_names
from ..season_rainfall import UnreadableSeasonFile, daily_rainfall, weekly_totals
from .variables import DAILY_RAINFALL, ONSET_CHANCE, WEEKLY_RAINFALL, MapVariable

if TYPE_CHECKING:
    import xarray as xr

# Day 0 is the issue date itself; lead bins start the day after (``web/src/lib/onset.ts``).
FIRST_LEAD_DAY = 1
_SPACING_TOLERANCE = 1e-3
# Points may sit off their lattice by this fraction of a cell (CSV coordinates are rounded).
_LATTICE_TOLERANCE = 0.01
# Country-masked grids leave much of their bounding box empty; scattered points
# such as district centroids would need a far sparser one.
_MIN_GRID_FILL = 1 / 16


class IrregularGrid(ValueError):
    """The source's latitudes or longitudes are not evenly spaced."""


@dataclass(frozen=True)
class Field:
    variable: MapVariable
    steps: tuple[int, ...]
    data: xr.DataArray  # time x step x lat x lon; loaded one issue at a time when written


@dataclass(frozen=True)
class FieldSet:
    issue_days: np.ndarray  # int32 days since 1970-01-01
    lats: np.ndarray
    lons: np.ndarray
    fields: tuple[Field, ...]
    attrs: dict[str, object] = field(default_factory=dict)  # the store's own descriptor

    def __post_init__(self) -> None:
        grid = (len(self.issue_days), len(self.lats), len(self.lons))
        for item in self.fields:
            issues, steps, ny, nx = item.data.shape
            if (issues, ny, nx) != grid or steps != len(item.steps):
                raise ValueError(f"{item.variable.name} does not match the store's grid")


def _evenly_spaced(values: np.ndarray) -> bool:
    if values.size < 3:
        return True
    gaps = np.diff(values)
    return bool(np.allclose(gaps, gaps[0], rtol=_SPACING_TOLERANCE))


def regular_grid(field: xr.DataArray, lat: str, lon: str) -> xr.DataArray:
    """The field with ascending latitudes and longitudes, or IrregularGrid if their
    spacing is uneven (the map layer addresses cells by a fixed step)."""
    ordered = field.sortby(lat).sortby(lon)
    for name in (lat, lon):
        if not _evenly_spaced(ordered[name].values):
            raise IrregularGrid(f"The forecast's {name} values are not evenly spaced")
    return ordered


def _issue_days(times: xr.DataArray) -> np.ndarray:
    return times.values.astype("datetime64[D]").astype("int64").astype("int32")


def raw_forecast_fields(season: xr.Dataset) -> FieldSet:
    """Daily rainfall for every lead day and its lead-week totals, from one model's
    season file (``tp`` over time x day x lat x lon)."""
    tp = daily_rainfall(season)
    try:
        lat, lon = lat_lon_names(tp)
    except KeyError as exc:
        raise UnreadableSeasonFile(str(exc)) from exc
    daily = regular_grid(tp, lat, lon).transpose("time", "day", lat, lon)
    leads = daily.sel(day=daily["day"] >= FIRST_LEAD_DAY)
    weekly = weekly_totals(daily).transpose("time", "week", lat, lon)
    return FieldSet(
        issue_days=_issue_days(daily["time"]),
        lats=daily[lat].values.astype("float64"),
        lons=daily[lon].values.astype("float64"),
        fields=(
            Field(DAILY_RAINFALL, tuple(int(d) for d in leads["day"].values), leads),
            Field(WEEKLY_RAINFALL, tuple(range(1, weekly.sizes["week"] + 1)), weekly),
        ),
    )


def _lattice(values: np.ndarray, name: str) -> np.ndarray:
    """The evenly spaced axis the values sit on, from their smallest gap."""
    unique = np.unique(values)
    if unique.size < 2:
        raise IrregularGrid(f"The forecast has too few {name} values to make a grid")
    step = np.diff(unique).min()
    cells = (unique - unique[0]) / step
    if not np.allclose(cells, np.rint(cells), atol=_LATTICE_TOLERANCE):
        raise IrregularGrid(f"The forecast's {name} values are not on a regular grid")
    return unique[0] + step * np.arange(int(np.rint(cells[-1])) + 1)


def _cell_index(values: np.ndarray, axis: np.ndarray) -> np.ndarray:
    return np.rint((values - axis[0]) / (axis[1] - axis[0])).astype("int64")


def _days_since_epoch(dates: list[str]) -> np.ndarray:
    return np.array(dates, dtype="datetime64[D]").astype("int64").astype("int32")


def onset_fields(forecast: dict, resolution: str) -> FieldSet:
    """Onset probabilities per lead bin on the regular grid the forecast's points
    sit on, from ``parse_blend_forecast``'s output. Points that do not fill a grid
    (district centroids) raise IrregularGrid: those stay vector areas."""
    import xarray as xr

    points = forecast["points"]
    lats = np.array([p["lat"] for p in points], dtype="float64")
    lons = np.array([p["lon"] for p in points], dtype="float64")
    lat_axis, lon_axis = _lattice(lats, "latitude"), _lattice(lons, "longitude")
    if len(points) < _MIN_GRID_FILL * lat_axis.size * lon_axis.size:
        raise IrregularGrid("The forecast's points are too scattered to fill a grid")

    probs = np.array([p["probs"] for p in points], dtype="float64")  # point x issue x bin
    issues, bins = probs.shape[1], probs.shape[2]
    grid = np.full((issues, bins, lat_axis.size, lon_axis.size), np.nan)
    grid[:, :, _cell_index(lats, lat_axis), _cell_index(lons, lon_axis)] = probs.transpose(1, 2, 0)
    return FieldSet(
        issue_days=_days_since_epoch(forecast["issue_dates"]),
        lats=lat_axis,
        lons=lon_axis,
        fields=(Field(ONSET_CHANCE[resolution], tuple(range(1, bins + 1)), xr.DataArray(grid)),),
        attrs={"onset_threshold": forecast["onset_threshold"]},
    )
