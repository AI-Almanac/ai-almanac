"""A season file's daily rainfall and its lead-week totals.

A season file holds daily rainfall ``tp`` in mm/day over time (issue date) x day
(lead day, ``day d = issue + d``) x lat x lon. Lead weeks match the onset lead
bins in ``web/src/lib/onset.ts`` (week 1 = issue + 1..7, week 4 = issue + 22..28).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import xarray as xr

LEAD_WEEKS: tuple[tuple[int, int], ...] = ((1, 7), (8, 14), (15, 21), (22, 28))
_DAYS_PER_WEEK = 7


class UnreadableSeasonFile(ValueError):
    """A season file is missing, or lacks the rainfall variable or its coordinates."""


def daily_rainfall(dataset: xr.Dataset) -> xr.DataArray:
    if "tp" not in dataset or not {"time", "day"} <= set(dataset["tp"].dims):
        raise UnreadableSeasonFile("The forecast's rainfall file is missing daily rainfall")
    return dataset["tp"]


def weekly_totals(daily: xr.DataArray) -> xr.DataArray:
    """Rainfall summed over each lead week; NaN where any of the week's days is missing,
    so a short rollout never passes off a partial week as a whole one."""
    import xarray as xr

    if not daily.sizes["day"]:
        raise UnreadableSeasonFile("The forecast has no lead days")
    weeks = []
    for first, last in LEAD_WEEKS:
        window = daily.sel(day=slice(first, last))
        # A short on-disk rollout can leave an empty slice that HDF5 cannot read.
        if window.sizes["day"] < _DAYS_PER_WEEK:
            weeks.append(xr.full_like(daily.isel(day=0, drop=True), float("nan"), dtype=float))
            continue
        total = window.sum("day", min_count=1)
        weeks.append(total.where(window.count("day") == _DAYS_PER_WEEK))
    return xr.concat(weeks, dim="week")
