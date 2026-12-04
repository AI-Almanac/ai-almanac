"""Reading a raw forecast's season files: one model's daily rainfall and its lead weeks.

A raw forecast (models, no blend) publishes one ``<model>_season_forecast.nc``
per model: daily rainfall ``tp`` in mm/day over time (issue date) x day (lead
day, ``day d = issue + d``) x lat x lon. Lead weeks match the onset lead bins in
``web/src/lib/onset.ts`` (week 1 = issue + 1..7, week 4 = issue + 22..28).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, BinaryIO

from .forecast_pipeline import season_output_name

if TYPE_CHECKING:
    import xarray as xr

LEAD_WEEKS: tuple[tuple[int, int], ...] = ((1, 7), (8, 14), (15, 21), (22, 28))
_DAYS_PER_WEEK = 7
_SEASON_SUFFIX = season_output_name("")


class UnreadableSeasonFile(ValueError):
    """A season file is missing, or lacks the rainfall variable or its coordinates."""


def season_model_id(filename: str) -> str | None:
    """The model a published season file belongs to, or None for any other file."""
    if not filename.endswith(_SEASON_SUFFIX):
        return None
    return filename.removesuffix(_SEASON_SUFFIX) or None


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
