from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pytest
import xarray as xr
from sqlalchemy import text

from ai_almanac.server.db import get_db
from ai_almanac.server.services.focus_area import FocusBox, FocusUnits
from ai_almanac.server.services.metrics import (
    build_job_grids,
    cached_job_metrics,
    compute_job_cell,
    compute_job_metrics,
)
from ai_almanac.server.services.storage import get_storage


class FakeStorage:
    def __init__(self, root: Path):
        self.root = root

    def list_nc_output_files(self, job_id: str) -> list[Path]:
        output = self.root / job_id / "output"
        return sorted(output.glob("spatial_metrics_*.nc")) + sorted(
            output.glob("e2s_spatial_metrics_*.nc")
        )

    def find_nc_output_file(self, job_id: str, model: str, window: str) -> str | None:
        output = self.root / job_id / "output"
        for prefix in ("spatial_metrics", "e2s_spatial_metrics"):
            for candidate_window in (window, window.replace("-", ",")):
                matches = list(output.glob(f"{prefix}_{model}_{candidate_window}.nc"))
                if matches:
                    return str(matches[0])
        return None

    def open_nc_dataset(self, path):
        return xr.load_dataset(path)


def write_metrics_file(
    root: Path,
    job_id: str,
    filename: str,
    model: str,
    window: str,
    variables: dict[str, np.ndarray],
) -> None:
    output = root / job_id / "output"
    output.mkdir(parents=True, exist_ok=True)
    lats = np.array([10.0, 11.0])
    lons = np.array([40.0, 41.0])
    ds = xr.Dataset(
        {name: (("lat", "lon"), values) for name, values in variables.items()},
        coords={"lat": lats, "lon": lons},
        attrs={"model": model, "verification_window": window},
    )
    ds.to_netcdf(output / filename)


def test_result_coverage_uses_finite_cells_on_the_frozen_outlines(tmp_path: Path) -> None:
    def zone(name, west):
        ring = [[west, 9], [west + 1, 9], [west + 1, 12], [west, 12], [west, 9]]
        return {
            "properties": {"name": name},
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        }

    area = FocusUnits(
        level="adm2",
        units=["West Shewa", "South West Shewa"],
        geometry={"features": [zone("West Shewa", 39.5), zone("South West Shewa", 40.5)]},
    )
    write_metrics_file(
        tmp_path,
        "job",
        "spatial_metrics_aifs_1-7.nc",
        "aifs",
        "1-7",
        {
            "mean_mae": np.array([[np.nan, 3.0], [np.nan, 5.0]]),
            "false_alarm_rate": np.array([[np.nan, 0.3], [np.nan, np.nan]]),
        },
    )
    row = compute_job_metrics("job", FakeStorage(tmp_path), area=area).windows[0]
    assert row.coverage is not None and row.coverage.cells == 2
    assert row.coverage.by_area == {"West Shewa": 0, "South West Shewa": 2}
    assert row.coverage_by_metric["false_alarm_rate"].cells == 1
    assert row.metrics["mean_mae"].mean == 4.0


@pytest.mark.asyncio
@pytest.mark.parametrize("names", [[], [None], ["A", "A"], ["A"]])
async def test_legacy_masks_without_named_outlines_keep_readable_metrics(client, names):
    await client.get("/jobs")
    job_id = str(uuid.uuid4())
    shape = {"type": "Polygon", "coordinates": [[[39, 9], [42, 9], [42, 12], [39, 9]]]}
    features = [{"properties": {"name": name}, "geometry": shape} for name in names]
    area = {"level": "adm2", "units": ["A", "B"], "geometry": {"features": features}}
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, status, config_json, created_at) "
                "SELECT :job, id, 'obs', 'complete', :config, :created FROM users WHERE external_id = 'local'"
            ),
            {
                "job": job_id,
                "config": json.dumps({"romp_params": {"focus_area": area}}),
                "created": datetime.now(UTC).isoformat(),
            },
        )
    root = Path(get_storage().job_output_uri(job_id)[0]).parent.parent
    write_metrics_file(
        root,
        job_id,
        "spatial_metrics_aifs_1-7.nc",
        "aifs",
        "1-7",
        {"mean_mae": np.array([[np.nan, 3.0], [np.nan, 5.0]])},
    )
    response = await client.get(f"/jobs/{job_id}/metrics")
    assert response.status_code == 200, response.text
    row = response.json()["windows"][0]
    assert row["metrics"]["mean_mae"]["mean"] == 4
    assert row.get("coverage") is None
    assert row["coverage_unavailable"] is True


def test_scoped_metrics_refresh_only_unsigned_or_missing_coverage(tmp_path):
    area = FocusBox(lat_min=9, lat_max=12, lon_min=39, lon_max=42)
    write_metrics_file(
        tmp_path,
        "job",
        "spatial_metrics_aifs_1-7.nc",
        "aifs",
        "1-7",
        {"mean_mae": np.array([[np.nan, 3.0], [np.nan, 5.0]])},
    )
    result = compute_job_metrics("job", FakeStorage(tmp_path), area=area)
    cache = result.model_dump(mode="json")
    assert cached_job_metrics(cache, area=area) == result
    row = cache["windows"][0]
    row["coverage"].pop("cell_signature")
    assert cached_job_metrics(cache, area=area) is None
    row.pop("coverage")
    assert cached_job_metrics(cache, area=area) is None
    assert cached_job_metrics(cache) is not None


def test_comparing_cell_locations_ignores_axis_order_and_excludes_nonfinite_values(tmp_path):
    area = FocusBox(lat_min=9, lat_max=12, lon_min=-2, lon_max=1)
    signatures = []
    for job, lats, lons, data in [
        ("a", [10, 11], [359, 0], [[3, np.inf], [np.nan, 5]]),
        ("b", [11, 10], [-1, 0], [[np.nan, 5], [3, np.nan]]),
        ("c", [10, 11], [-1, 0], [[np.nan, 3], [5, np.nan]]),
    ]:
        output = tmp_path / job / "output"
        output.mkdir(parents=True)
        xr.Dataset(
            {"mean_mae": (("lon", "lat"), np.asarray(data).T)},
            coords={"lat": lats, "lon": lons},
            attrs={"model": job, "verification_window": "1-7"},
        ).to_netcdf(output / f"spatial_metrics_{job}_1-7.nc")
        row = compute_job_metrics(job, FakeStorage(tmp_path), area=area).windows[0]
        assert row.coverage and row.coverage.cells == 2
        assert row.metrics["mean_mae"].mean == 4
        signatures.append(row.coverage.cell_signature)
    assert signatures[0] == signatures[1] != signatures[2]


def test_compute_job_metrics_includes_e2s_all_window_units(tmp_path: Path) -> None:
    job_id = "job-1"
    write_metrics_file(
        tmp_path,
        job_id,
        "e2s_spatial_metrics_aifs_all.nc",
        "aifs",
        "all",
        {
            "rmse": np.array([[1.0, 2.0], [3.0, 4.0]]),
            "mae": np.array([[0.5, 1.5], [2.5, 3.5]]),
            "bias": np.array([[-1.0, 0.0], [1.0, 2.0]]),
            "acc": np.array([[0.1, 0.2], [0.3, 0.4]]),
        },
    )

    result = compute_job_metrics(job_id, FakeStorage(tmp_path))

    window = result.windows[0]
    assert window.window == "all"
    assert set(window.metrics) == {"rmse", "mae", "bias", "acc"}
    assert window.metrics["mae"].unit == "mm"
    assert window.metrics["acc"].unit == "dimensionless"


def test_build_job_grids_collects_map_metrics_from_every_file(tmp_path: Path) -> None:
    job_id = "job-1"
    write_metrics_file(
        tmp_path,
        job_id,
        "spatial_metrics_aifs_1,15.nc",
        "aifs",
        "1,15",
        {
            "miss_rate": np.array([[0.123456789, np.nan], [0.5, 1.0]]),
            "mae_2001": np.array([[1.0, 2.0], [3.0, 4.0]]),
        },
    )
    write_metrics_file(
        tmp_path,
        job_id,
        "e2s_spatial_metrics_aifs_all.nc",
        "aifs",
        "all",
        {"rmse": np.array([[1.0, 2.0], [3.0, 4.0]])},
    )

    result = build_job_grids(job_id, FakeStorage(tmp_path))

    by_key = {(g.window, g.metric): g for g in result.grids}
    assert set(by_key) == {("1-15", "miss_rate"), ("all", "rmse")}
    miss_rate = by_key[("1-15", "miss_rate")]
    assert miss_rate.values == [[0.1235, None], [0.5, 1.0]]
    assert (miss_rate.min, miss_rate.unit) == (0.123456789, "fraction")
    assert by_key[("all", "rmse")].unit == "mm"


@pytest.mark.asyncio
async def test_grids_endpoint_serves_stored_payload_without_rebuilding(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.get("/jobs")
    job_id = "stored-grids-job"
    async with get_db() as conn:
        user_id = (
            await conn.execute(text("SELECT id FROM users WHERE external_id = 'local'"))
        ).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, status, config_json, created_at) "
                "VALUES (:id, :uid, 'dataset-1', 'complete', '{}', :created_at)"
            ),
            {"id": job_id, "uid": user_id, "created_at": datetime.now(UTC).isoformat()},
        )
    output_dir = Path(get_storage().job_output_uri(job_id)[0])
    write_metrics_file(
        output_dir.parent.parent,
        job_id,
        "e2s_spatial_metrics_aifs_all.nc",
        "aifs",
        "all",
        {"rmse": np.array([[1.0, 2.0], [3.0, 4.0]])},
    )

    first = await client.get(f"/jobs/{job_id}/grids")

    def fail_if_rebuilt(*args, **kwargs):
        raise AssertionError("stored grids should be served without reading the NetCDFs")

    monkeypatch.setattr("ai_almanac.server.routers.jobs.build_job_grids", fail_if_rebuilt)
    second = await client.get(f"/jobs/{job_id}/grids")

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert [g["metric"] for g in second.json()["grids"]] == ["rmse"]


def test_compute_job_cell_compares_shared_dynamic_metrics(tmp_path: Path) -> None:
    job_id = "job-1"
    write_metrics_file(
        tmp_path,
        job_id,
        "e2s_spatial_metrics_aifs_all.nc",
        "aifs",
        "all",
        {
            "rmse": np.array([[1.0, 2.0], [3.0, 4.0]]),
            "mae": np.array([[2.0, 3.0], [4.0, 5.0]]),
        },
    )
    write_metrics_file(
        tmp_path,
        job_id,
        "e2s_spatial_metrics_climatology_all.nc",
        "climatology",
        "all",
        {
            "rmse": np.array([[0.5, 1.0], [1.5, 2.0]]),
            "mae": np.array([[1.0, 1.0], [1.0, 1.0]]),
            "acc": np.array([[0.1, 0.1], [0.1, 0.1]]),
        },
    )

    result = compute_job_cell(job_id, FakeStorage(tmp_path), "aifs", "all", 10.1, 40.2)

    assert set(result.metrics) == {"rmse", "mae"}
    assert result.metrics["rmse"].model == 1.0
    assert result.metrics["rmse"].baseline == 0.5
    assert result.metrics["rmse"].delta == 0.5
    assert result.metrics["mae"].unit == "mm"
    assert result.mae_series == []


def test_compute_job_cell_returns_model_metrics_without_baseline(
    tmp_path: Path,
) -> None:
    job_id = "job-1"
    write_metrics_file(
        tmp_path,
        job_id,
        "e2s_spatial_metrics_aifs_all.nc",
        "aifs",
        "all",
        {"acc": np.array([[0.1, 0.2], [0.3, 0.4]])},
    )

    result = compute_job_cell(job_id, FakeStorage(tmp_path), "aifs", "all", 10.1, 40.2)

    assert set(result.metrics) == {"acc"}
    assert result.metrics["acc"].model == 0.1
    assert result.metrics["acc"].baseline is None
    assert result.metrics["acc"].delta is None


@pytest.mark.asyncio
async def test_metrics_endpoint_loads_serialized_cache_after_restart(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.get("/jobs")
    job_id = str(uuid.uuid4())
    cached_metrics = {
        "job_id": job_id,
        "windows": [],
        "grid": None,
        "bbox": None,
    }
    async with get_db() as conn:
        user_id = (
            await conn.execute(text("SELECT id FROM users WHERE external_id = 'local'"))
        ).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO jobs "
                "(id, user_id, dataset_id, status, config_json, created_at, metrics_cache) "
                "VALUES (:id, :uid, 'dataset-1', 'complete', '{}', :created_at, :cache)"
            ),
            {
                "id": job_id,
                "uid": user_id,
                "created_at": datetime.now(UTC).isoformat(),
                "cache": json.dumps(cached_metrics),
            },
        )

    def fail_if_recomputed(*args, **kwargs):
        raise AssertionError("persisted metrics should be returned without recomputing")

    monkeypatch.setattr(
        "ai_almanac.server.routers.jobs.compute_job_metrics",
        fail_if_recomputed,
    )

    response = await client.get(f"/jobs/{job_id}/metrics")

    assert response.status_code == 200
    assert response.json() == cached_metrics


def test_metrics_parses_onset_provenance_attrs_and_ignores_climatology_doy_file(
    tmp_path: Path,
) -> None:
    job_id = "job-prov"
    output = tmp_path / job_id / "output"
    output.mkdir(parents=True, exist_ok=True)
    lats = np.array([10.0, 11.0])
    lons = np.array([40.0, 41.0])

    ds = xr.Dataset(
        {"false_alarm_rate": (("lat", "lon"), np.array([[0.1, 0.2], [0.3, 0.4]]))},
        coords={"lat": lats, "lon": lons},
        attrs={
            "model": "aifs",
            "verification_window": "1-15",
            "tolerance_days": 3,
            "onset_rule": "moron_robertson",
            "onset_rule_params": json.dumps({"wet_days": 5}),
            "onset_rule_fingerprint": "deadbeef01",
            "momp_version": "0.5.0",
            "onset_percentage_threshold": 0.6,
        },
    )
    ds.to_netcdf(output / "spatial_metrics_aifs_1-15.nc")

    clim_da = xr.DataArray(
        np.array([[150.0, 155.0], [160.0, 165.0]]),
        dims=("lat", "lon"),
        coords={"lat": lats, "lon": lons},
        name="onset_doy",
    )
    clim_da.to_netcdf(output / "climatology_onset_doy_1998-2024.nc")

    class StorageWithClim(FakeStorage):
        def list_nc_output_files(self, jid: str) -> list[Path]:
            # Even if a storage returns climatology_onset_doy here, compute_job_metrics skips it.
            return super().list_nc_output_files(jid) + sorted(
                (self.root / jid / "output").glob("climatology_onset_doy_*.nc")
            )

        def list_climatology_onset_files(self, jid: str) -> list[Path]:
            return sorted((self.root / jid / "output").glob("climatology_onset_doy_*.nc"))

    storage = StorageWithClim(tmp_path)

    metrics = compute_job_metrics(job_id, storage)
    assert len(metrics.windows) == 1
    w = metrics.windows[0]
    assert w.onset_rule == "moron_robertson"
    assert w.onset_rule_params == {"wet_days": 5}
    assert w.onset_rule_fingerprint == "deadbeef01"
    assert w.momp_version == "0.5.0"
    assert w.onset_percentage_threshold == 0.6

    grids = build_job_grids(job_id, storage)
    clim_grids = [g for g in grids.grids if g.metric == "climatology_onset_doy"]
    assert len(clim_grids) == 1
    assert clim_grids[0].model == "climatology"
    assert clim_grids[0].window == "climatology"
    assert clim_grids[0].unit == "day_of_year"
    assert clim_grids[0].values == [[150.0, 155.0], [160.0, 165.0]]

    cell = compute_job_cell(job_id, storage, "aifs", "1-15", 10.0, 40.0)
    assert cell.climatology_onset_doy == 150.0


@pytest.mark.parametrize(
    ("lats", "lons", "values", "expected"),
    [
        (np.array([10.0]), np.array([40.0, 41.0, 42.0]), np.array([[150.0, 155.0, 160.0]]), 155.0),
        (
            np.array([10.0, 11.0, 12.0]),
            np.array([41.0]),
            np.array([[150.0], [155.0], [160.0]]),
            155.0,
        ),
    ],
)
def test_compute_job_cell_and_grids_handle_1xn_and_nx1_climatology_grids(
    tmp_path: Path,
    lats: np.ndarray,
    lons: np.ndarray,
    values: np.ndarray,
    expected: float,
) -> None:
    job_id = "job-strip"
    output = tmp_path / job_id / "output"
    output.mkdir(parents=True, exist_ok=True)
    xr.Dataset(
        {"false_alarm_rate": (("lat", "lon"), np.full(values.shape, 0.25))},
        coords={"lat": lats, "lon": lons},
        attrs={"model": "aifs", "verification_window": "1-15"},
    ).to_netcdf(output / "spatial_metrics_aifs_1-15.nc")
    xr.DataArray(
        values, dims=("lat", "lon"), coords={"lat": lats, "lon": lons}, name="onset_doy"
    ).to_netcdf(output / "climatology_onset_doy_1998-2024.nc")

    class StorageWithClim(FakeStorage):
        def list_climatology_onset_files(self, jid: str) -> list[Path]:
            return sorted((self.root / jid / "output").glob("climatology_onset_doy_*.nc"))

    storage = StorageWithClim(tmp_path)
    cell = compute_job_cell(job_id, storage, "aifs", "1-15", 11.0, 41.0)
    assert cell.climatology_onset_doy == expected

    grids = build_job_grids(job_id, storage)
    clim_grids = [g for g in grids.grids if g.metric == "climatology_onset_doy"]
    assert len(clim_grids) == 1
    assert clim_grids[0].values == values.tolist()
