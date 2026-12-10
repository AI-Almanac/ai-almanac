"""Onset forecast outputs parsed into the fields a map store holds.

The raw season adapter and the field types are shared with the forecast
containers (``ai_almanac_tools.maps.fields``); this module adds the onset
adapter, which only the server builds.
"""

from __future__ import annotations

import numpy as np
from ai_almanac_tools.maps.fields import Field, FieldSet, IrregularGrid
from ai_almanac_tools.maps.variables import ONSET_CHANCE

# Points may sit off their lattice by this fraction of a cell (CSV coordinates are rounded).
_LATTICE_TOLERANCE = 0.01
# Country-masked grids leave much of their bounding box empty; scattered points
# such as district centroids would need a far sparser one.
_MIN_GRID_FILL = 1 / 16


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
