"""Small files of the kinds a workspace holds."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import xarray as xr

if TYPE_CHECKING:
    from ai_almanac.server.services.forecast_pipeline import TrajectoryKey


def write_nc(path: Path, seed: float = 1.0) -> Path:
    path.write_bytes(_nc_bytes(seed))
    return path


@lru_cache(maxsize=8)
def _nc_bytes(seed: float) -> bytes:
    """Identical inputs have identical bytes even across runs that share a ledger."""
    ds = xr.Dataset(
        {"far": (("lat", "lon"), np.full((3, 4), seed), {"units": "1"})},
        coords={"lat": [1.0, 2.0, 3.0], "lon": [10.0, 11.0, 12.0, 13.0]},
    )
    return bytes(ds.to_netcdf(engine="h5netcdf"))


def write_png(path: Path) -> Path:
    from PIL import Image

    Image.new("RGB", (4, 4), (10, 20, 30)).save(path, format="PNG")
    return path


def mark_trajectory_stored(store: Path, key: TrajectoryKey, issue_date: date) -> None:
    """Only the file name matters when listing stored issue dates."""
    path = Path(key.uri(store, issue_date))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def season_rainfall() -> xr.DataArray:
    times = np.array(["2026-07-01", "2026-07-08"], dtype="datetime64[ns]")
    tp = np.stack([np.full((3, 4), 1.0), np.full((3, 4), 5.0)])
    return xr.DataArray(
        tp,
        name="tp",
        dims=("time", "lat", "lon"),
        coords={"time": times, "lat": [1.0, 2.0, 3.0], "lon": [10.0, 11.0, 12.0, 13.0]},
    )


def write_season_nc(path: Path) -> Path:
    season_rainfall().to_netcdf(path, engine="h5netcdf")
    return path
