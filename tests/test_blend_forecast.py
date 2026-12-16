"""Blend forecast map payloads: CSV reshaping and the per-view endpoint.

Parser tests run on inline CSVs. Endpoint tests write the forecast CSVs to the
local artifact store, index them, and read them back through the API.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from ai_almanac.server.services.blend_forecast import (
    DAILY_COLUMNS,
    DEFAULT_VIEW,
    SUPPORTED_VIEWS,
    WEEKLY_COLUMNS,
    available_views,
    parse_blend_forecast,
)
from ai_almanac.settings import settings

_CSV = """id,time,lat,lon,onset_threshold,cv_week1,cv_week2,cv_week3,cv_week4,cv_later
9.0_39.0,2024-06-01,9.0,39.0,20,0.123456,0.2,0.3,0.1,0.276544
9.0_39.0,2024-06-08,9.0,39.0,20,0.5,0.5,,0,0
8.5_40.0,2024-06-08,,,20,1,0,0,0,0
"""

_WEEKLY_FILE = "blended_forecast_probabilities.csv"
_DAILY_FILE = "daily_onset_probabilities.csv"


def _daily_csv() -> str:
    """One point, one issue date: day d carries d/1000 and Later the remainder."""
    days = [d / 1000 for d in range(1, 29)]
    later = round(1 - sum(days), 3)
    weeks = [round(sum(days[w * 7 : (w + 1) * 7]), 3) for w in range(4)]
    header = ["id", "time", "lat", "lon", *DAILY_COLUMNS, *WEEKLY_COLUMNS]
    row = ["Ada’a", "2024-06-01", "8.9", "38.8", *days, later, *weeks, later]
    return ",".join(header) + "\n" + ",".join(str(v) for v in row) + "\n"


def test_parse_blend_forecast_aligns_points_on_issue_dates() -> None:
    result = parse_blend_forecast(_CSV, WEEKLY_COLUMNS)

    assert result["issue_dates"] == ["2024-06-01", "2024-06-08"]
    assert result["onset_threshold"] == 20.0
    first, second = result["points"]
    assert (first["lat"], first["lon"]) == (9.0, 39.0)
    assert first["probs"] == [[0.123, 0.2, 0.3, 0.1, 0.277], [0.5, 0.5, 0.0, 0.0, 0.0]]
    # Coordinates fall back to the point id; a missing issue date reads as no forecast.
    assert (second["lat"], second["lon"]) == (8.5, 40.0)
    assert second["probs"] == [[0.0] * 5, [1.0, 0.0, 0.0, 0.0, 0.0]]


def test_parse_blend_forecast_reads_daily_columns_in_lead_order() -> None:
    result = parse_blend_forecast(_daily_csv(), DAILY_COLUMNS)

    (point,) = result["points"]
    (probs,) = point["probs"]
    assert len(probs) == 29
    assert probs[:3] == [0.001, 0.002, 0.003]
    assert probs[27] == 0.028
    assert probs[28] == pytest.approx(1 - sum(d / 1000 for d in range(1, 29)), abs=1e-3)
    # No threshold column in the daily CSV.
    assert result["onset_threshold"] is None


def test_parse_blend_forecast_reads_weekly_sums_from_the_daily_csv() -> None:
    (point,) = parse_blend_forecast(_daily_csv(), WEEKLY_COLUMNS)["points"]

    assert point["probs"][0][0] == round(sum(d / 1000 for d in range(1, 8)), 3)


def test_each_view_caches_under_its_own_payload_name() -> None:
    names = [view.payload_name for view in SUPPORTED_VIEWS]

    assert len(set(names)) == len(names)
    # Bypass pre-climatology cached payloads for historical jobs.
    assert DEFAULT_VIEW.payload_name == "blend_forecast.v2.json"


def test_available_views_follow_the_csvs_present() -> None:
    assert available_views([_WEEKLY_FILE, "other.csv"]) == [
        {"model": "weekly_model", "resolution": "weekly"}
    ]
    assert available_views([_DAILY_FILE, _WEEKLY_FILE]) == [
        {"model": "weekly_model", "resolution": "weekly"},
        {"model": "daily_model", "resolution": "weekly"},
        {"model": "daily_model", "resolution": "daily"},
    ]


@pytest.fixture
def day_level_blend_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enable_day_level_blend", True)


async def _insert_forecast_job(user_id: str, job_id: str) -> None:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, job_type, status, "
                "config_json, created_at) VALUES (:id, :uid, 'obs-1', 'forecast', "
                "'complete', '{}', :now)"
            ),
            {"id": job_id, "uid": user_id, "now": datetime.now(UTC).isoformat()},
        )


async def _publish_output(job_id: str, filename: str, body: str) -> None:
    from ai_almanac.server.db import get_db
    from ai_almanac.server.services.storage import get_storage

    path = get_storage().result_file_path(job_id, "output", filename)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO job_artifacts (id, job_id, kind, filename, media_type, "
                "size_bytes, checksum, storage_key, created_at) VALUES "
                "(:id, :job_id, 'output', :filename, 'text/csv', :size, 'x', :key, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "job_id": job_id,
                "filename": filename,
                "size": len(body),
                "key": f"{job_id}/output/{filename}",
                "now": datetime.now(UTC).isoformat(),
            },
        )


async def _forecast_job(user_id: str, *files: tuple[str, str]) -> str:
    job_id = str(uuid.uuid4())
    await _insert_forecast_job(user_id, job_id)
    for filename, body in files:
        await _publish_output(job_id, filename, body)
    return job_id


@pytest.mark.asyncio
async def test_blend_forecast_defaults_to_the_weekly_blend(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV))

    resp = await client.get(f"/jobs/{job_id}/blend-forecast", headers=as_new_user)

    body = resp.json()
    assert resp.status_code == 200
    assert body["issue_dates"] == ["2024-06-01", "2024-06-08"]
    assert len(body["points"][0]["probs"][0]) == 5
    assert body["available_views"] == [{"model": "weekly_model", "resolution": "weekly"}]


@pytest.mark.asyncio
async def test_blend_forecast_is_compressed_only_for_clients_that_accept_gzip(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV))
    url = f"/jobs/{job_id}/blend-forecast"

    gzipped = await client.get(url, headers={**as_new_user, "Accept-Encoding": "gzip"})
    plain = await client.get(url, headers={**as_new_user, "Accept-Encoding": "identity"})

    assert gzipped.headers["content-encoding"] == "gzip"
    assert "content-encoding" not in plain.headers
    assert gzipped.json() == plain.json()


@pytest.mark.asyncio
async def test_blend_forecast_is_resent_only_when_it_changes(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV), (_DAILY_FILE, _daily_csv()))
    url = f"/jobs/{job_id}/blend-forecast"
    first = await client.get(url, headers=as_new_user)
    held = {**as_new_user, "If-None-Match": first.headers["etag"]}

    unchanged = await client.get(url, headers=held)
    # Turning on the day-level blend changes the views this forecast offers.
    monkeypatch.setattr(settings, "enable_day_level_blend", True)
    changed = await client.get(url, headers=held)

    assert unchanged.status_code == 304
    assert unchanged.content == b""
    assert changed.status_code == 200
    assert len(changed.json()["available_views"]) == 3


@pytest.mark.asyncio
async def test_blend_forecast_serves_each_view_from_its_csv(
    client, user_id: str, as_new_user: dict[str, str], day_level_blend_on
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV), (_DAILY_FILE, _daily_csv()))

    async def probs(model: str, resolution: str) -> list[float]:
        resp = await client.get(
            f"/jobs/{job_id}/blend-forecast",
            params={"model": model, "resolution": resolution},
            headers=as_new_user,
        )
        assert resp.status_code == 200
        assert len(resp.json()["available_views"]) == 3
        return resp.json()["points"][0]["probs"][0]

    assert await probs("weekly_model", "weekly") == [0.123, 0.2, 0.3, 0.1, 0.277]
    assert len(await probs("daily_model", "weekly")) == 5
    assert len(await probs("daily_model", "daily")) == 29


@pytest.mark.asyncio
async def test_blend_forecast_offers_only_the_weekly_blend_while_the_day_level_blend_is_off(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV), (_DAILY_FILE, _daily_csv()))

    resp = await client.get(
        f"/jobs/{job_id}/blend-forecast",
        params={"model": "daily_model", "resolution": "daily"},
        headers=as_new_user,
    )

    assert resp.status_code == 200
    assert resp.json()["points"] == []
    assert resp.json()["available_views"] == [{"model": "weekly_model", "resolution": "weekly"}]


@pytest.mark.asyncio
async def test_blend_forecast_without_the_daily_csv_is_empty_for_daily_views(
    client, user_id: str, as_new_user: dict[str, str], day_level_blend_on
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV))

    resp = await client.get(
        f"/jobs/{job_id}/blend-forecast",
        params={"model": "daily_model", "resolution": "daily"},
        headers=as_new_user,
    )

    assert resp.status_code == 200
    assert resp.json()["points"] == []


@pytest.mark.asyncio
async def test_blend_forecast_rejects_unsupported_views(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, _CSV))
    url = f"/jobs/{job_id}/blend-forecast"

    daily_weekly_blend = await client.get(
        url, params={"model": "weekly_model", "resolution": "daily"}, headers=as_new_user
    )
    unknown_model = await client.get(url, params={"model": "forest"}, headers=as_new_user)

    assert daily_weekly_blend.status_code == 422
    assert unknown_model.status_code == 422


@pytest.mark.asyncio
async def test_weekly_climatology_matches_blend_scoring_and_skips_missing_issues(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    # Logits for 20% earlier, four 10% weeks and 40% later. Conditional
    # climatology is a separate predictor and must never be substituted.
    csv = """id,time,cv_week1,prob_clim_mr_week1,prob_clim_mr_unc_earlier,prob_clim_mr_unc_week1,prob_clim_mr_unc_week2,prob_clim_mr_unc_week3,prob_clim_mr_unc_week4
9_39,2024-06-01,0.7,0,-1.38629,-2.19722,-2.19722,-2.19722,-2.19722
9_39,2024-06-08,0.8,0,0,0,NaN,0,0
10_40,2024-06-08,0.6,0,0,0,0,0,0
"""
    job_id = await _forecast_job(user_id, (_WEEKLY_FILE, csv))
    response = await client.get(f"/jobs/{job_id}/blend-forecast", headers=as_new_user)
    first, second = response.json()["points"]
    assert first["climatology"] == [[0.1, 0.1, 0.1, 0.1, 0.4], None]
    assert second["climatology"] == [None, [0.2, 0.2, 0.2, 0.2, 0]]
    assert first["probs"][0][0] == 0.7


def test_day_level_climatology_starts_after_issue_and_preserves_the_tail() -> None:
    headers = [f"clim_unc_p_onset_day_{day}" for day in range(29)]
    values = [0.2, *([0.01] * 7), *([0.02] * 21)]
    csv = f"id,time,{','.join(headers)}\n9_39,2024-06-01,{','.join(map(str, values))}\n"
    daily = parse_blend_forecast(csv, DAILY_COLUMNS)["points"][0]
    weekly = parse_blend_forecast(csv, WEEKLY_COLUMNS)["points"][0]
    assert daily["climatology"] == [[*values[1:], 0.31]]
    assert weekly["climatology"] == [[0.07, 0.14, 0.14, 0.14, 0.31]]
    assert "climatology" not in parse_blend_forecast(_daily_csv(), DAILY_COLUMNS)["points"][0]
