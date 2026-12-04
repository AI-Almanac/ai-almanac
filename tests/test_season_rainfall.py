"""Raw forecast rainfall map payloads: weekly totals and the season-rainfall endpoint.

Endpoint tests write a small season NetCDF to the local artifact store, index
it, and read it back through the API.
"""

from __future__ import annotations

import datetime as dt
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import xarray as xr
from sqlalchemy import text

from ai_almanac.server.services.season_rainfall import (
    MAX_MAP_CELLS,
    UnknownIssueDate,
    coarsened_for_map,
    season_model_id,
    season_rainfall,
    weekly_totals,
)
from ai_almanac.settings import settings

_ISSUES = ["2026-06-01", "2026-06-08"]
_LATS = [9.0, 8.5]
_LONS = [38.0, 38.5, 39.0]


def _season(lead_days: int = 45, issues: list[str] = _ISSUES) -> xr.Dataset:
    """Day d of the issue at index i rains (i + 1) * d mm, everywhere."""
    days = np.arange(lead_days + 1)
    rain = np.array([(i + 1) * days for i in range(len(issues))], dtype=float)
    tp = np.broadcast_to(rain[:, :, None, None], (len(issues), len(days), len(_LATS), len(_LONS)))
    return xr.Dataset(
        {"tp": (("time", "day", "lat", "lon"), tp.copy())},
        coords={
            "time": np.array(issues, dtype="datetime64[ns]"),
            "day": days,
            "lat": _LATS,
            "lon": _LONS,
        },
    )


def test_season_files_are_named_by_model() -> None:
    assert season_model_id("fuxi_season_forecast.nc") == "fuxi"
    assert season_model_id("blended_forecast_probabilities.csv") is None
    assert season_model_id("_season_forecast.nc") is None


def test_lead_weeks_start_the_day_after_issue() -> None:
    totals = weekly_totals(_season()["tp"].isel(time=0))

    assert totals.isel(lat=0, lon=0).values.tolist() == [28.0, 77.0, 126.0, 175.0]


def test_a_week_the_rollout_does_not_fully_reach_has_no_total() -> None:
    totals = weekly_totals(_season(lead_days=10)["tp"].isel(time=0))

    assert totals.isel(lat=0, lon=0).values[0] == 28.0
    assert np.isnan(totals.isel(lat=0, lon=0).values[1:]).all()


def test_rainfall_opens_on_the_latest_issue_date() -> None:
    payload = season_rainfall({"fuxi": _season()}, None)

    assert payload.issue_dates == _ISSUES
    assert payload.issue_date == "2026-06-08"
    assert [w.first_day for w in payload.lead_weeks] == [1, 8, 15, 22]
    model = payload.models[0]
    assert (model.model_id, model.lats, model.lons) == ("fuxi", _LATS, _LONS)
    assert model.weeks[0] == [[56.0] * 3] * 2


def test_a_model_not_issued_on_the_date_is_left_out() -> None:
    payload = season_rainfall(
        {"fuxi": _season(), "aifs": _season(issues=["2026-06-08"])}, dt.date(2026, 6, 1)
    )

    assert [m.model_id for m in payload.models] == ["fuxi"]
    assert payload.models[0].weeks[0][0][0] == 28.0


def test_an_issue_date_outside_the_forecast_is_refused() -> None:
    with pytest.raises(UnknownIssueDate):
        season_rainfall({"fuxi": _season()}, dt.date(2026, 7, 1))


def test_a_regional_grid_keeps_every_cell() -> None:
    field = _season()["tp"].isel(time=0, day=1)

    assert coarsened_for_map(field, "lat", "lon").shape == field.shape


def test_a_global_grid_is_averaged_into_blocks_that_fit_the_map() -> None:
    lats, lons = np.arange(-90, 90.25, 0.25), np.arange(0, 360, 0.25)
    field = xr.DataArray(
        np.ones((len(lats), len(lons))), coords={"lat": lats, "lon": lons}, dims=("lat", "lon")
    )

    coarse = coarsened_for_map(field, "lat", "lon")

    assert coarse.size <= MAX_MAP_CELLS
    assert float(coarse.mean()) == 1.0
    # 721 latitudes do not divide into blocks; the poles are still mapped.
    assert (float(coarse["lat"].min()), float(coarse["lat"].max())) == (-89.375, 90.0)
    assert not bool(coarse.isnull().any())


async def _insert_job(user_id: str, job_type: str = "forecast") -> str:
    from ai_almanac.server.db import get_db

    job_id = str(uuid.uuid4())
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, job_type, status, "
                "config_json, created_at) VALUES (:id, :uid, 'obs-1', :job_type, "
                "'complete', '{}', :now)"
            ),
            {
                "id": job_id,
                "uid": user_id,
                "job_type": job_type,
                "now": datetime.now(UTC).isoformat(),
            },
        )
    return job_id


async def _publish(job_id: str, filename: str, write) -> None:
    from ai_almanac.server.db import get_db
    from ai_almanac.server.services.storage import get_storage

    path = get_storage().result_file_path(job_id, "output", filename)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    write(Path(path))
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO job_artifacts (id, job_id, kind, filename, media_type, "
                "size_bytes, checksum, storage_key, created_at) VALUES "
                "(:id, :job_id, 'output', :filename, 'application/x-netcdf', :size, 'x', "
                ":key, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "job_id": job_id,
                "filename": filename,
                "size": path.stat().st_size,
                "key": f"{job_id}/output/{filename}",
                "now": datetime.now(UTC).isoformat(),
            },
        )


async def _raw_forecast(user_id: str) -> str:
    job_id = await _insert_job(user_id)
    await _publish(job_id, "fuxi_season_forecast.nc", lambda p: _season().to_netcdf(p))
    return job_id


@pytest.mark.asyncio
async def test_season_rainfall_serves_weekly_totals_by_issue_date(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _raw_forecast(user_id)
    url = f"/jobs/{job_id}/season-rainfall"

    latest = await client.get(url, headers=as_new_user)
    first = await client.get(url, params={"issue_date": "2026-06-01"}, headers=as_new_user)

    assert latest.status_code == 200
    assert latest.json()["issue_date"] == "2026-06-08"
    assert latest.json()["models"][0]["weeks"][3][1][2] == 350.0
    assert first.json()["models"][0]["weeks"][3][1][2] == 175.0


@pytest.mark.asyncio
async def test_season_rainfall_refuses_bad_issue_dates(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _raw_forecast(user_id)
    url = f"/jobs/{job_id}/season-rainfall"

    malformed = await client.get(url, params={"issue_date": "June"}, headers=as_new_user)
    unknown = await client.get(url, params={"issue_date": "2026-07-01"}, headers=as_new_user)

    assert malformed.status_code == 422
    assert unknown.status_code == 422
    assert "not issued on 2026-07-01" in unknown.json()["detail"]


@pytest.mark.asyncio
async def test_season_rainfall_refuses_an_unreadable_file(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _insert_job(user_id)
    await _publish(job_id, "fuxi_season_forecast.nc", lambda p: p.write_bytes(b"not netcdf"))

    resp = await client.get(f"/jobs/{job_id}/season-rainfall", headers=as_new_user)

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_season_rainfall_refuses_a_listed_file_that_is_gone(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    from ai_almanac.server.services.storage import get_storage

    job_id = await _raw_forecast(user_id)
    get_storage().result_file_path(job_id, "output", "fuxi_season_forecast.nc").unlink()

    resp = await client.get(f"/jobs/{job_id}/season-rainfall", headers=as_new_user)

    assert resp.status_code == 422
    assert "missing" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_season_rainfall_is_empty_for_a_forecast_without_season_files(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _insert_job(user_id)

    resp = await client.get(f"/jobs/{job_id}/season-rainfall", headers=as_new_user)

    assert resp.status_code == 200
    assert resp.json()["models"] == []


@pytest.mark.asyncio
async def test_season_rainfall_is_only_for_forecasts(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _insert_job(user_id, job_type="benchmark")

    resp = await client.get(f"/jobs/{job_id}/season-rainfall", headers=as_new_user)

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_season_rainfall_is_private_to_the_job_owner(
    client, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "auth_mode", "proxy")
    monkeypatch.setattr(settings, "admin_subjects", "boss")
    monkeypatch.setattr(settings, "admin_emails", "")
    job_id = await _raw_forecast(user_id)

    resp = await client.get(
        f"/jobs/{job_id}/season-rainfall", headers={"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}
    )

    assert resp.status_code == 404
