"""Spatial metrics aggregation from ROMP and Earth2Studio output NetCDF files.

The aggregation functions are synchronous and run via asyncio.to_thread(); the async
shell at the bottom keeps a job's whole-grid metrics cached on its row.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel

from ai_almanac.server import tables
from ai_almanac.server.db import get_db

from .focus_area import (
    CellCoverage,
    FocusArea,
    FocusUnits,
    ScoringGrid,
    named_outlines,
    outline_features,
)
from .run_summaries import focus_area_of
from .skill_files import METRIC_VARIABLES
from .storage import StorageBackend

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

UNIT_MAP: dict[str, str] = {
    "false_alarm_rate": "fraction",
    "miss_rate": "fraction",
    "rmse": "mm",
    "mae": "mm",
    "acc": "dimensionless",
    "bias": "mm",
    "climatology_onset_doy": "day_of_year",
}


class MetricStats(BaseModel):
    mean: float
    min: float
    max: float
    p25: float
    p50: float
    p75: float
    p90: float
    unit: str


class WindowMetrics(BaseModel):
    window: str
    model: str
    tolerance_days: int | None
    metrics: dict[str, MetricStats]
    coverage: CellCoverage | None = None
    coverage_unavailable: bool = False
    coverage_by_metric: dict[str, CellCoverage] = {}
    onset_rule: str | None = None
    onset_rule_params: dict[str, Any] | None = None
    onset_rule_fingerprint: str | None = None
    momp_version: str | None = None
    onset_percentage_threshold: float | None = None


class GridInfo(BaseModel):
    lats: list[float]
    lons: list[float]


class JobMetrics(BaseModel):
    job_id: str
    windows: list[WindowMetrics]
    grid: GridInfo | None = None
    bbox: dict | None = None


class JobGridResponse(BaseModel):
    job_id: str
    model: str
    window: str
    metric: str
    lats: list[float]
    lons: list[float]
    values: list[list[float | None]]
    unit: str
    min: float
    max: float


class JobGrids(BaseModel):
    """Every map-ready grid for one job, built once from its metrics NetCDFs and stored."""

    job_id: str
    grids: list[JobGridResponse]


class CellMetricComparison(BaseModel):
    model: float | None
    baseline: float | None
    delta: float | None
    unit: str


class CellMaePoint(BaseModel):
    year: int
    model: float | None
    baseline: float | None
    delta: float | None


class JobCellResponse(BaseModel):
    job_id: str
    model: str
    window: str
    requested_lat: float
    requested_lon: float
    lat: float
    lon: float
    metrics: dict[str, CellMetricComparison]
    mae_series: list[CellMaePoint]
    climatology_onset_doy: float | None = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_climatology_onset_file(path: object) -> bool:
    name = PurePosixPath(str(path)).name
    return name.startswith("climatology_onset_doy_") and name.endswith(".nc")


def _get_nc_files(storage: StorageBackend, job_id: str) -> list:
    return [
        path
        for path in storage.list_nc_output_files(job_id)
        if not _is_climatology_onset_file(path)
    ]


def _get_climatology_onset_files(storage: StorageBackend, job_id: str) -> list:
    if hasattr(storage, "list_climatology_onset_files"):
        return list(storage.list_climatology_onset_files(job_id))
    found = [
        path for path in storage.list_nc_output_files(job_id) if _is_climatology_onset_file(path)
    ]
    if found:
        return found
    if hasattr(storage, "list_result_files") and hasattr(storage, "result_file_path"):
        paths = []
        for kind, filename in storage.list_result_files(job_id):
            if kind == "output" and _is_climatology_onset_file(filename):
                resolved = storage.result_file_path(job_id, "output", filename)
                if resolved is not None:
                    paths.append(resolved)
        return paths
    return []


def _open_nc(storage: StorageBackend, path):
    return storage.open_nc_dataset(path)


def _parse_provenance_attrs(attrs: dict) -> dict[str, Any]:
    onset_rule = str(attrs["onset_rule"]) if attrs.get("onset_rule") else None
    onset_rule_params: dict[str, Any] | None = None
    raw_params = attrs.get("onset_rule_params")
    if isinstance(raw_params, dict):
        onset_rule_params = raw_params
    elif isinstance(raw_params, str) and raw_params.strip():
        try:
            parsed = json.loads(raw_params)
            if isinstance(parsed, dict):
                onset_rule_params = parsed
        except json.JSONDecodeError:
            logger.warning("Ignoring malformed onset_rule_params NetCDF attribute")
    onset_rule_fingerprint = (
        str(attrs["onset_rule_fingerprint"]) if attrs.get("onset_rule_fingerprint") else None
    )
    momp_version = str(attrs["momp_version"]) if attrs.get("momp_version") else None
    onset_pct: float | None = None
    raw_pct = attrs.get("onset_percentage_threshold")
    if raw_pct is not None and not isinstance(raw_pct, bool):
        try:
            val = float(raw_pct)
            if math.isfinite(val):
                onset_pct = val
        except (TypeError, ValueError):
            logger.warning("Ignoring malformed onset_percentage_threshold NetCDF attribute")
    return {
        "onset_rule": onset_rule,
        "onset_rule_params": onset_rule_params,
        "onset_rule_fingerprint": onset_rule_fingerprint,
        "momp_version": momp_version,
        "onset_percentage_threshold": onset_pct,
    }


def _normalize_lat_lon(ds):
    rename = {}
    for name in set(ds.dims) | set(ds.coords):
        lower = str(name).lower()
        if lower in {"lat", "latitude"} and name != "lat":
            rename[name] = "lat"
        elif lower in {"lon", "longitude"} and name != "lon":
            rename[name] = "lon"
    return ds.rename(rename) if rename else ds


def _climatology_onset_da(ds):
    ds = _normalize_lat_lon(ds)
    for preferred in ("climatology_onset_doy", "onset_doy", "onset_day"):
        if preferred in ds.data_vars and _is_numeric_grid_var(ds, preferred):
            return ds[preferred]
    for var in ds.data_vars:
        if _is_numeric_grid_var(ds, str(var)):
            return ds[var]
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compute_job_metrics(
    job_id: str,
    storage: StorageBackend,
    lat_min: float | None = None,
    lat_max: float | None = None,
    lon_min: float | None = None,
    lon_max: float | None = None,
    *,
    area: FocusArea | None = None,
) -> JobMetrics:
    """Aggregate spatial_metrics_*.nc and e2s_spatial_metrics_*.nc files into stats."""
    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("numpy/xarray not available on this server") from exc

    scoped = area is not None
    if _legacy_mask(area):
        area = None
    nc_files = _get_nc_files(storage, job_id)
    has_bbox = any(v is not None for v in (lat_min, lat_max, lon_min, lon_max))

    windows: list[WindowMetrics] = []
    grid_info: GridInfo | None = None
    actual_bbox: dict | None = None
    selection = None
    previous_grid = None

    for nc_file in nc_files:
        ds = _open_nc(storage, nc_file)

        if grid_info is None and "lat" in ds.coords and "lon" in ds.coords:
            grid_info = GridInfo(
                lats=[float(v) for v in sorted(ds.lat.values)],
                lons=[float(v) for v in sorted(ds.lon.values)],
            )

        if has_bbox:
            lats = ds.lat.values
            lons = ds.lon.values
            if lat_min is not None:
                lats = lats[lats >= lat_min]
            if lat_max is not None:
                lats = lats[lats <= lat_max]
            if lon_min is not None:
                lons = lons[lons >= lon_min]
            if lon_max is not None:
                lons = lons[lons <= lon_max]
            ds = ds.sel(lat=lats, lon=lons)

        if actual_bbox is None and "lat" in ds.coords and "lon" in ds.coords:
            lats = ds.lat.values
            lons = ds.lon.values
            if len(lats) and len(lons):
                actual_bbox = {
                    "lat_min": float(lats.min()),
                    "lat_max": float(lats.max()),
                    "lon_min": float(lons.min()),
                    "lon_max": float(lons.max()),
                }

        model = str(ds.attrs.get("model", ""))
        window_label = str(ds.attrs.get("verification_window", "")).replace(",", "-")
        tolerance_days = int(ds.attrs["tolerance_days"]) if "tolerance_days" in ds.attrs else None
        provenance = _parse_provenance_attrs(ds.attrs)

        scored = None
        per_metric = {}
        skill_variables = set(ds.data_vars).intersection(METRIC_VARIABLES.values())
        if area is not None and "lat" in ds.coords and "lon" in ds.coords:
            lat, lon = ds.lat.values.astype(float), ds.lon.values.astype(float)
            grid = (lat.tobytes(), lon.tobytes())
            if grid != previous_grid:
                selection = ScoringGrid(area, lat, lon)
                previous_grid = grid
            scored = np.zeros((lat.size, lon.size), dtype=bool)

        metrics: dict[str, MetricStats] = {}
        for var in ds.data_vars:
            arr = ds[var].values.astype(float)
            var_str = str(var)
            if selection is not None and scored is not None and set(ds[var].dims) == {"lat", "lon"}:
                grid_values = arr if ds[var].dims[0] == "lat" else arr.T
                arr = selection.values(grid_values)
                if not _is_annual_mae(var_str):
                    finite = np.isfinite(grid_values)
                    if not skill_variables or var_str in skill_variables:
                        scored |= finite
                    per_metric[var_str] = selection.coverage(finite)
            valid = arr[np.isfinite(arr)]
            if not valid.size:
                continue
            metrics[var_str] = MetricStats(
                mean=float(np.mean(valid)),
                min=float(np.min(valid)),
                max=float(np.max(valid)),
                p25=float(np.percentile(valid, 25)),
                p50=float(np.percentile(valid, 50)),
                p75=float(np.percentile(valid, 75)),
                p90=float(np.percentile(valid, 90)),
                unit=UNIT_MAP.get(var_str, "days"),
            )
        ds.close()
        coverage = selection.coverage(scored) if selection and scored is not None else None
        windows.append(
            WindowMetrics(
                window=window_label,
                model=model,
                tolerance_days=tolerance_days,
                metrics=metrics,
                coverage=coverage,
                coverage_unavailable=scoped and coverage is None,
                coverage_by_metric={k: v for k, v in per_metric.items() if v != coverage},
                **provenance,
            )
        )

    windows.sort(key=lambda w: (w.model == "climatology", w.window))
    return JobMetrics(job_id=job_id, windows=windows, grid=grid_info, bbox=actual_bbox)


# Rounded so the stored payload stays small; maps and tooltips never show more precision.
_GRID_DECIMALS = 4


def _is_annual_mae(var: str) -> bool:
    return var.startswith("mae_") and var.removeprefix("mae_").isdigit()


def _is_numeric_grid_var(ds, var: str) -> bool:
    import numpy as np

    da = ds[var]
    return "lat" in da.dims and "lon" in da.dims and np.issubdtype(da.dtype, np.number)


def _map_vars(ds) -> list[str]:
    """Grid variables the map can draw; per-year MAE stays out because only the cell
    inspector's time series reads it."""
    return [
        str(var)
        for var in ds.data_vars
        if _is_numeric_grid_var(ds, str(var)) and not _is_annual_mae(str(var))
    ]


def _as_lat_lon_grid(da):
    extra_singleton_dims = [
        dim for dim in da.dims if dim not in ("lat", "lon") and da.sizes[dim] == 1
    ]
    if extra_singleton_dims:
        da = da.squeeze(dim=extra_singleton_dims, drop=True)
    return da.transpose("lat", "lon")


def _grid_response(job_id: str, model: str, window: str, metric: str, da) -> JobGridResponse:
    import numpy as np

    da = _as_lat_lon_grid(da)
    arr = da.values.astype(float)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D array for {metric!r}, got {arr.ndim}D {arr.shape}")
    valid = arr[~np.isnan(arr)]
    return JobGridResponse(
        job_id=job_id,
        model=model,
        window=window,
        metric=metric,
        lats=[float(v) for v in da.lat.values],
        lons=[float(v) for v in da.lon.values],
        values=np.where(np.isnan(arr), None, arr.round(_GRID_DECIMALS)).tolist(),
        unit=UNIT_MAP.get(metric, "days"),
        min=float(valid.min()) if len(valid) else 0.0,
        max=float(valid.max()) if len(valid) else 0.0,
    )


def build_job_grids(job_id: str, storage: StorageBackend) -> JobGrids:
    """Read every metrics NetCDF for a job once and collect all its map grids."""
    grids: list[JobGridResponse] = []
    for nc_file in _get_nc_files(storage, job_id):
        ds = _open_nc(storage, nc_file)
        model = str(ds.attrs.get("model", ""))
        window = str(ds.attrs.get("verification_window", "")).replace(",", "-")
        grids.extend(_grid_response(job_id, model, window, var, ds[var]) for var in _map_vars(ds))
        ds.close()
    for clim_file in _get_climatology_onset_files(storage, job_id):
        ds = _open_nc(storage, clim_file)
        da = _climatology_onset_da(ds)
        if da is not None:
            grids.append(
                _grid_response(job_id, "climatology", "climatology", "climatology_onset_doy", da)
            )
        ds.close()
    return JobGrids(job_id=job_id, grids=grids)


# ponytail: per-instance cache of whole parsed files (~1 MB each); outputs of
# complete jobs never change, so there is no invalidation.
@lru_cache(maxsize=32)
def _metrics_file(storage: StorageBackend, job_id: str, model: str, window: str):
    path = storage.find_nc_output_file(job_id, model, window)
    return _open_nc(storage, path) if path else None


@lru_cache(maxsize=32)
def _climatology_onset_file(storage: StorageBackend, job_id: str):
    files = _get_climatology_onset_files(storage, job_id)
    if not files:
        return None
    return _open_nc(storage, files[0])


def compute_job_cell(
    job_id: str,
    storage: StorageBackend,
    model: str,
    window: str,
    lat: float,
    lon: float,
    baseline_model: str = "climatology",
) -> JobCellResponse:
    """Return model-vs-baseline metrics for the nearest grid cell."""
    import numpy as np

    ds_model = _metrics_file(storage, job_id, model, window)
    if ds_model is None:
        raise FileNotFoundError(f"Grid file for {model}/{window} not found")
    ds_baseline = _metrics_file(storage, job_id, baseline_model, window)

    lats = ds_model.lat.values.astype(float)
    lons = ds_model.lon.values.astype(float)
    cell_lat = float(lats[int(np.abs(lats - lat).argmin())])
    cell_lon = float(lons[int(np.abs(lons - lon).argmin())])

    def read_cell(ds, var: str) -> float | None:
        if ds is None or var not in ds.data_vars:
            return None
        da = ds[var].transpose("lat", "lon")
        ds_lat_idx = int(np.abs(da.lat.values.astype(float) - cell_lat).argmin())
        ds_lon_idx = int(np.abs(da.lon.values.astype(float) - cell_lon).argmin())
        value = float(da.values[ds_lat_idx, ds_lon_idx])
        return None if np.isnan(value) else value

    def delta(model_value: float | None, baseline_value: float | None) -> float | None:
        if model_value is None or baseline_value is None:
            return None
        return model_value - baseline_value

    metric_vars = set(_map_vars(ds_model))
    annual_vars = {str(var) for var in ds_model.data_vars if _is_annual_mae(str(var))}
    if ds_baseline is not None:
        metric_vars &= set(_map_vars(ds_baseline))
        annual_vars &= {str(var) for var in ds_baseline.data_vars}

    metrics: dict[str, CellMetricComparison] = {}
    for metric in sorted(metric_vars):
        model_value = read_cell(ds_model, metric)
        baseline_value = read_cell(ds_baseline, metric)
        metrics[metric] = CellMetricComparison(
            model=model_value,
            baseline=baseline_value,
            delta=delta(model_value, baseline_value),
            unit=UNIT_MAP.get(metric, "days"),
        )

    mae_series = []
    for year in sorted(int(var.removeprefix("mae_")) for var in annual_vars):
        model_value = read_cell(ds_model, f"mae_{year}")
        baseline_value = read_cell(ds_baseline, f"mae_{year}")
        mae_series.append(
            CellMaePoint(
                year=year,
                model=model_value,
                baseline=baseline_value,
                delta=delta(model_value, baseline_value),
            )
        )

    clim_doy: float | None = None
    ds_clim = _climatology_onset_file(storage, job_id)
    if ds_clim is not None:
        da_clim = _climatology_onset_da(ds_clim)
        if da_clim is not None:
            da_clim = _as_lat_lon_grid(da_clim)
            c_lat_idx = int(np.abs(da_clim.lat.values.astype(float) - cell_lat).argmin())
            c_lon_idx = int(np.abs(da_clim.lon.values.astype(float) - cell_lon).argmin())
            val = float(da_clim.values[c_lat_idx, c_lon_idx])
            if not np.isnan(val):
                clim_doy = val

    return JobCellResponse(
        job_id=job_id,
        model=model,
        window=window,
        requested_lat=lat,
        requested_lon=lon,
        lat=cell_lat,
        lon=cell_lon,
        metrics=metrics,
        mae_series=mae_series,
        climatology_onset_doy=clim_doy,
    )


# ---------------------------------------------------------------------------
# Cached whole-grid metrics (async shell)
# ---------------------------------------------------------------------------


def _legacy_mask(area: FocusArea | None) -> bool:
    """A saved mask can supply scores without enough information to reconstruct coverage."""
    return isinstance(area, FocusUnits) and (
        not outline_features(area) or (area.level != "adm0" and not named_outlines(area))
    )


def cached_job_metrics(
    value: object, *, area: FocusArea | None = None, allow_unsigned: bool = False
) -> JobMetrics | None:
    """A job row's ``metrics_cache`` as metrics; None when unset or unreadable."""
    if not value:
        return None
    try:
        if isinstance(value, (str, bytes, bytearray)):
            result = JobMetrics.model_validate_json(value)
        else:
            result = JobMetrics.model_validate(value)
        if area:
            unusable = _legacy_mask(area) or not result.grid
            unsigned = any(
                not row.coverage or not row.coverage.cell_signature for row in result.windows
            )
            if unsigned and not (unusable or allow_unsigned):
                return None
            if unusable or unsigned:
                for row in result.windows:
                    row.coverage_unavailable = True
                    row.coverage = None
                    row.coverage_by_metric = {}
        return result
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid persisted metrics cache")
        return None


async def job_metrics(
    job_id: str, cache: object = None, *, config: dict | None = None
) -> JobMetrics:
    """A finished job's whole-grid metrics: ``cache`` (its row's ``metrics_cache``) when
    it holds them, else computed now and cached so the next read is free."""
    from .storage import get_storage

    area = focus_area_of(config or {})
    cached = cached_job_metrics(cache, area=area)
    if cached:
        return cached
    computed = await asyncio.to_thread(compute_job_metrics, job_id, get_storage(), area=area)
    async with get_db() as conn:
        await conn.execute(
            sa.update(tables.jobs)
            .where(tables.jobs.c.id == job_id)
            .values(metrics_cache=computed.model_dump(mode="json"))
        )
    return computed
