"""Prepare the same daily observations for every remote benchmark."""

from __future__ import annotations

import logging
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path


def _log(message: str) -> None:
    print(message, flush=True)


def _size_summary(obj) -> str:
    sizes = getattr(obj, "sizes", {})
    if not sizes:
        return "size=unknown"
    return ", ".join(f"{name}={value}" for name, value in sizes.items())


def _required_obs_date_ranges(
    romp_params: dict,
    dataset_config: dict,
) -> list[tuple[datetime, datetime]]:
    start = datetime.strptime(romp_params.get("start_date", "2019-05-01"), "%Y-%m-%d")
    end = datetime.strptime(romp_params.get("end_date", "2024-07-31"), "%Y-%m-%d")
    start_year = int(romp_params.get("start_year_clim", start.year))
    end_year = int(romp_params.get("end_year_clim", end.year))
    end_buffer_days = int(dataset_config.get("obs_end_buffer_days", 47))

    fallback_date = romp_params.get("fallback_date")
    if isinstance(fallback_date, str):
        fallback_month_day = datetime.strptime(f"2000-{fallback_date}", "%Y-%m-%d")
        start_month, start_day = min(
            (start.month, start.day),
            (fallback_month_day.month, fallback_month_day.day),
        )
    else:
        start_month, start_day = start.month, start.day

    years = range(min(start.year, start_year), max(end.year, end_year) + 1)
    return [
        (
            datetime(year, start_month, start_day),
            datetime(year, end.month, end.day) + timedelta(days=end_buffer_days),
        )
        for year in years
    ]


def _remote_obs_provider(config: dict) -> str:
    return str(config.get("provider", "local")).lower()


def uses_remote_obs(config: dict) -> bool:
    return _remote_obs_provider(config) == "era5_arco"


def fetch_remote_obs(dataset_config: dict, romp_params: dict, local_obs: Path) -> None:
    provider = _remote_obs_provider(dataset_config)
    _log(f"==> Preparing remote obs provider={provider}")
    if provider == "era5_arco":
        _fetch_era5_daily_precip_from_arco(dataset_config, romp_params, local_obs)
        return
    raise ValueError(f"Unsupported remote obs provider: {provider!r}")


def _write_romp_daily_obs_files(by_year: dict[int, list], obs_var: str, local_obs: Path) -> None:
    import numpy as np
    import pandas as pd
    import xarray as xr

    for year, parts in sorted(by_year.items()):
        _log(f"  writing obs file for {year}: {len(parts)} daily chunks")
        da = xr.concat(parts, dim="time").sortby("time")
        _, unique_indexes = np.unique(pd.to_datetime(da.time.values), return_index=True)
        da = da.isel(time=sorted(unique_indexes))
        da = da.rename({"time": "TIME", "lat": "LATITUDE", "lon": "LONGITUDE"})
        da = da.transpose("TIME", "LATITUDE", "LONGITUDE")
        da.name = obs_var
        out_ds = da.to_dataset()
        out_ds[obs_var].attrs.update({"units": "mm/day", "time_step": "day"})
        out_path = local_obs / f"{year}.nc"
        _log(f"  saving {out_path.name}: {_size_summary(out_ds)}")
        out_ds.to_netcdf(out_path)
        _log(f"  wrote: {out_path.name} ({out_ds.sizes.get('TIME', 0)} days)")


@contextmanager
def _tool_logs_to_stdout():
    """Send ai_almanac_tools progress logs to stdout, which the run log tees."""
    tools_logger = logging.getLogger("ai_almanac_tools")
    handler = logging.StreamHandler(sys.stdout)
    previous_level = tools_logger.level
    tools_logger.addHandler(handler)
    tools_logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        tools_logger.removeHandler(handler)
        tools_logger.setLevel(previous_level)


def _fetch_era5_daily_precip_from_arco(
    dataset_config: dict,
    romp_params: dict,
    local_obs: Path,
) -> None:
    import gc

    import xarray as xr

    from ai_almanac_tools.bbox import BBox
    from ai_almanac_tools.sources import era5_arco

    source_url = dataset_config.get("arco_url", era5_arco.URL)
    precip_var = dataset_config.get("precip_var", era5_arco.PRECIP_VARIABLE)
    obs_var = romp_params.get("obs_var", "RAINFALL")
    unit_cvt = float(dataset_config.get("unit_cvt", era5_arco.METRES_TO_MM))
    bbox = BBox.parse(dataset_config.get("lat_bounds"), dataset_config.get("lon_bounds"))
    ranges = _required_obs_date_ranges(romp_params, dataset_config)

    first_start = min(start for start, _ in ranges)
    last_end = max(end for _, end in ranges)
    requested_days = sum((end - start).days + 1 for start, end in ranges)
    _log(
        "==> Fetching ERA5 daily total precipitation from ARCO ERA5 "
        f"({first_start.date()} to {last_end.date()}, "
        f"windows={len(ranges)}, days={requested_days})"
    )

    # Checked up front so a recent season past the store fails before hours of earlier fetches.
    era5_arco.require_coverage(
        era5_arco.open_hourly(source_url, precip_var), first_start.date(), last_end.date()
    )

    for index, (start, end) in enumerate(ranges, start=1):
        _log(f"  ARCO window {index}/{len(ranges)}: processing {start.date()} to {end.date()}")

        # Open a fresh store for each window so the Zarr chunk cache is bounded to
        # one season's worth of reads and is released before the next window.
        _log(f"  opening ARCO Zarr store: {source_url}")
        hourly = era5_arco.open_hourly(source_url, precip_var)
        _log(f"  prepared ARCO source variable: {_size_summary(hourly)}")
        with _tool_logs_to_stdout():
            month_paths = era5_arco.write_daily_months(
                hourly,
                start.date(),
                end.date(),
                local_obs,
                bbox=bbox,
                scale=unit_cvt,
                name=obs_var,
            )
        del hourly
        gc.collect()

        for year, paths in sorted(month_paths.items()):
            datasets = [xr.open_dataset(path) for path in paths]
            try:
                parts = [
                    _canonicalize_data_array(ds_part[obs_var].astype(float), obs_var).load()
                    for ds_part in datasets
                ]
            finally:
                for ds_part in datasets:
                    ds_part.close()
            _write_romp_daily_obs_files({year: parts}, obs_var, local_obs)
            for path in paths:
                path.unlink(missing_ok=True)
            del datasets, parts
            gc.collect()


def _canonical_dim_name(name: str) -> str:
    lower = name.lower()
    if lower in {"time", "valid_time"}:
        return "time"
    if lower in {"lat", "latitude"}:
        return "lat"
    if lower in {"lon", "longitude"}:
        return "lon"
    return name


def _canonicalize_data_array(da, variable_name: str):
    rename = {
        name: canonical
        for name in set(da.dims).union(da.coords)
        if (canonical := _canonical_dim_name(str(name))) != name
    }
    da = da.rename(rename)
    missing = {"time", "lat", "lon"} - set(da.dims)
    if missing:
        raise ValueError(f"{variable_name} is missing required dimensions: {sorted(missing)}")
    return da.transpose("time", "lat", "lon").sortby(["time", "lat", "lon"])
