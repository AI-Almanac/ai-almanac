"""Gridded rainfall verification metrics — RMSE, MAE, bias, ACC per grid cell.

Runs as a subprocess after ROMP's onset scoring, with xarray alone, so it runs
in the benchmark environment as is. Failure does not fail the ROMP benchmark.
The output file name (`e2s_spatial_metrics_*.nc`) and the `compute_e2s_metrics`
job setting are stored contracts from when Earth2Studio computed these, so they
keep their names.

Inputs (from ROMP_* env vars):
  ROMP_OBS_DIR / ROMP_MODEL_DIR — directories of yearly `.nc` files
  ROMP_DIR_OUT                  — where to write `e2s_spatial_metrics_*.nc`
  ROMP_MODEL_NAME               — included in output filenames + attrs
  ROMP_OBS_VAR / ROMP_MODEL_VAR — variable names within the NetCDF files
  ROMP_START_DATE / ROMP_END_DATE — optional ISO date clip
"""

from __future__ import annotations

import os
from pathlib import Path

import xarray as xr

DIM_ALIASES = {
    "TIME": "time",
    "Time": "time",
    "LATITUDE": "lat",
    "latitude": "lat",
    "Latitude": "lat",
    "LONGITUDE": "lon",
    "longitude": "lon",
    "Longitude": "lon",
}


def _select_metric_variable(ds: xr.Dataset, preferred: str) -> xr.DataArray:
    if preferred in ds.data_vars:
        return _canonicalize_data_array(ds[preferred])
    numeric_vars = [
        name
        for name, da in ds.data_vars.items()
        if {"time", "lat", "lon"}.issubset(set(_canonicalize_dim(dim) for dim in da.dims))
    ]
    if not numeric_vars:
        raise RuntimeError(f"No metric variable found; preferred {preferred!r}")
    return _canonicalize_data_array(ds[numeric_vars[0]])


def _canonicalize_dim(dim: str) -> str:
    return DIM_ALIASES.get(dim, dim)


def _canonicalize_data_array(da: xr.DataArray) -> xr.DataArray:
    rename = {dim: _canonicalize_dim(dim) for dim in da.dims if _canonicalize_dim(dim) != dim}
    result = da.rename(rename) if rename else da
    missing = {"time", "lat", "lon"} - set(result.dims)
    if missing:
        raise RuntimeError(f"Metric variable {da.name!r} is missing dimensions: {sorted(missing)}")
    result = result.transpose("time", "lat", "lon")
    if result.lat.values[0] > result.lat.values[-1]:
        result = result.sortby("lat")
    if result.lon.values[0] > result.lon.values[-1]:
        result = result.sortby("lon")
    return result


def _clip_time_range(da: xr.DataArray) -> xr.DataArray:
    start = os.environ.get("ROMP_START_DATE")
    end = os.environ.get("ROMP_END_DATE")
    if start or end:
        return da.sel(time=slice(start, end))
    return da


def _paired(model_da: xr.DataArray, obs_da: xr.DataArray) -> tuple[xr.DataArray, xr.DataArray]:
    """Both fields masked to the samples where both are present, so every metric
    at a cell is computed over the same days."""
    both = model_da.notnull() & obs_da.notnull()
    return model_da.where(both), obs_da.where(both)


def rmse(model_da: xr.DataArray, obs_da: xr.DataArray) -> xr.DataArray:
    return ((model_da - obs_da) ** 2).mean("time") ** 0.5


def mae(model_da: xr.DataArray, obs_da: xr.DataArray) -> xr.DataArray:
    return abs(model_da - obs_da).mean("time")


def bias(model_da: xr.DataArray, obs_da: xr.DataArray) -> xr.DataArray:
    return (model_da - obs_da).mean("time")


def acc(model_da: xr.DataArray, obs_da: xr.DataArray) -> xr.DataArray:
    """Anomaly correlation against each cell's own mean over the period — with no
    separate climatology this is the temporal Pearson correlation. It matches
    the values earth2studio's `acc` gave before (zero climatology, then each
    field centered on its mean over time), so earlier runs stay comparable."""
    model_anomaly = model_da - model_da.mean("time")
    obs_anomaly = obs_da - obs_da.mean("time")
    covariance = (model_anomaly * obs_anomaly).sum("time")
    spread = ((model_anomaly**2).sum("time") * (obs_anomaly**2).sum("time")) ** 0.5
    return covariance / spread.where(spread > 0)


SPATIAL_METRICS = {"rmse": rmse, "mae": mae, "bias": bias, "acc": acc}


def spatial_metrics(model_da: xr.DataArray, obs_da: xr.DataArray) -> xr.Dataset:
    """Each metric over time at every grid cell, as (lat, lon) fields."""
    model_da, obs_da = _paired(model_da, obs_da)
    return xr.Dataset(
        {
            name: metric(model_da, obs_da).transpose("lat", "lon").rename(name)
            for name, metric in SPATIAL_METRICS.items()
        }
    )


def main() -> None:
    obs_dir = Path(os.environ["ROMP_OBS_DIR"])
    model_dir = Path(os.environ["ROMP_MODEL_DIR"])
    out_dir = Path(os.environ["ROMP_DIR_OUT"])
    model_name = os.environ["ROMP_MODEL_NAME"]
    obs_var = os.environ.get("ROMP_OBS_VAR", "RAINFALL")
    model_var = os.environ.get("ROMP_MODEL_VAR", "tp")

    obs_files = sorted(obs_dir.glob("*.nc"))
    model_files = sorted(model_dir.glob("*.nc"))
    if not obs_files or not model_files:
        raise RuntimeError(
            "Cannot compute rainfall verification metrics without obs and model NetCDF files"
        )

    print("==> Computing rainfall verification metrics (RMSE, MAE, ACC, bias)...")
    obs_ds = xr.open_mfdataset(obs_files, combine="by_coords")
    model_ds = xr.open_mfdataset(model_files, combine="by_coords")
    try:
        obs_da = _clip_time_range(_select_metric_variable(obs_ds, obs_var))
        model_da = _clip_time_range(_select_metric_variable(model_ds, model_var))

        if not (obs_da.lat.equals(model_da.lat) and obs_da.lon.equals(model_da.lon)):
            model_da = model_da.interp(lat=obs_da.lat, lon=obs_da.lon, method="linear")

        obs_da, model_da = xr.align(obs_da, model_da, join="inner")
        if obs_da.sizes.get("time", 0) == 0:
            raise RuntimeError("No overlapping time steps for rainfall verification metrics")

        out_ds = spatial_metrics(model_da, obs_da)
        out_ds.attrs["model"] = model_name
        out_ds.attrs["verification_window"] = "all"

        out_path = out_dir / f"e2s_spatial_metrics_{model_name}_all.nc"
        out_ds.to_netcdf(out_path)
        print(f"Rainfall verification metrics saved to: {out_path}")
    finally:
        obs_ds.close()
        model_ds.close()


if __name__ == "__main__":
    main()
