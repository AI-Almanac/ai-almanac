"""Unit and integration tests for the Forecast Scheduling System."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from ai_almanac.server.db import get_db, get_or_create_user
from ai_almanac.server.services import forecast_schedules as schedule_service
from ai_almanac.server.services import job_submission, workspaces
from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    ForecastModel,
    GlobalGrid,
    ModelRun,
    SeasonPlan,
)
from ai_almanac.server.services.schedule_domain import (
    CadenceSpec,
    ScheduleValidationError,
    due_at,
    estimate_schedule_resources,
    first_issue_date,
    following_issue_date,
    is_missing_data_stale,
    resolve_catchup_target,
    validate_cadence_and_lead_day,
)
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.tables import forecast_schedules, jobs, workspace_items
from ai_almanac.settings import settings

CreateSchedule = Callable[..., Awaitable[dict]]
KIREMT = SeasonWindow(
    name="Kiremt", onset_search_start="05-01", reference_onset="06-01", last_issue_date="07-31"
)


def _fake_model_source() -> dict:
    return {
        "id": "src-fuxi",
        "kind": "model",
        "name": "FuXi",
        "path": "/tmp/fake-fuxi",
        "status": "ready",
        "visibility": "shared",
        "owner_id": None,
        "metadata": {"forecast_model_id": "fuxi", "init_days": "0,3", "unit_cvt": 1.0},
    }


def _stub_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub forecast basis resolution so schedule tests don't need real NetCDF archives."""

    async def fake_resolve_basis(body, user_id):
        is_blend = body.blend_id is not None
        return job_submission.ForecastBasis(
            model_names=["fuxi"],
            forecast_model_ids=["fuxi"],
            sources_by_name={"fuxi": _fake_model_source()},
            window=body.season or (KIREMT if is_blend else SeasonWindow()),
            dataset_id="obs-1",
            region_id="ethiopia",
            blend_fields={
                "blend_id": body.blend_id,
                "blend_config_snapshot": {"name": "Ethiopia Blend"} if is_blend else None,
            },
            subject="This blend" if is_blend else "These models",
        )

    monkeypatch.setattr(job_submission, "resolve_forecast_basis", fake_resolve_basis)


def _stub_forecast_submission(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub job building and submission to insert a real queued `jobs` row."""
    submitted: list[str] = []

    async def fake_build(body, user_id, *, today, schedule_id=None, **_):
        config = {
            "blend_id": body.blend_id,
            "init_source": body.params.init_source,
            "schedule_id": schedule_id,
        }
        run = ModelRun(
            "fuxi", ForecastModel("fuxi", "FuXi", "base", None), 1.0, GlobalGrid(), (today,)
        )
        plan = SeasonPlan(today.year, body.params.init_source, CANONICAL_LEAD_DAY, (run,))
        return job_submission.ForecastJob(dataset_id="ds-1", run_id=None, plan=plan, config=config)

    async def fake_submit(job, user_id, **_):
        row = {
            "id": f"fc-job-{len(submitted) + 1}",
            "user_id": user_id,
            "dataset_id": job.dataset_id,
            "job_type": "forecast",
            "status": "queued",
            "config_json": json.dumps(job.config),
            "created_at": datetime.now(UTC).isoformat(),
        }
        async with get_db() as conn:
            await conn.execute(sa.insert(jobs).values(**row))
        submitted.append(row["id"])
        return job_submission.forecast_row_to_out(row, user_id)

    monkeypatch.setattr(job_submission, "build_forecast_job", fake_build)
    monkeypatch.setattr(job_submission, "submit_forecast_job", fake_submit)
    return submitted


@pytest.fixture
def submitted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the forecast basis and submission; the ids of submitted forecast jobs."""
    _stub_basis(monkeypatch)
    return _stub_forecast_submission(monkeypatch)


# Before any May 2026 issue date is due, so creating a fixture schedule starts no run.
BEFORE_MAY = datetime(2026, 4, 30, tzinfo=UTC)


@pytest.fixture
def create(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, submitted: list[str]
) -> CreateSchedule:
    """Create a daily standalone schedule for May 2026 at ``now``, with field overrides."""

    async def _create(headers: dict | None = None, now: datetime = BEFORE_MAY, **overrides) -> dict:
        _freeze(monkeypatch, now)
        body = {
            "name": "Daily FuXi",
            "models": ["src-fuxi"],
            "params": {"extent": "global"},
            "cadence_kind": "daily",
            "start_date": "2026-05-01",
            "end_date": "2026-05-31",
            **overrides,
        }
        resp = await client.post("/forecast-schedules", json=body, headers=headers)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return _create


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Whether upstream init data is published; flip `.available` to change it."""
    state = SimpleNamespace(available=True)

    async def fake_available(init_source, issue_date, **_):
        return state.available

    monkeypatch.setattr(schedule_service, "init_data_available", fake_available)
    return state


@pytest.fixture
def aifs2_only(monkeypatch: pytest.MonkeyPatch, submitted: list[str]) -> None:
    """Every schedule's one model is AIFS2, which can only start from IFS data."""
    stubbed = job_submission.resolve_forecast_basis
    aifs2 = {**_fake_model_source(), "metadata": {"forecast_model_id": "aifs2", "init_days": "0"}}

    async def aifs2_basis(body, user_id):
        return dataclasses.replace(await stubbed(body, user_id), sources_by_name={"fuxi": aifs2})

    monkeypatch.setattr(job_submission, "resolve_forecast_basis", aifs2_basis)


async def _set_job(job_id: str, **values) -> None:
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == job_id).values(**values))


async def _tick(day: int, hour: int, minute: int = 0) -> schedule_service.SchedulerTickOut:
    return await schedule_service.run_scheduler_tick(
        now=datetime(2026, 5, day, hour, minute, tzinfo=UTC)
    )


def _freeze(monkeypatch: pytest.MonkeyPatch, when: datetime) -> None:
    monkeypatch.setattr(schedule_service, "_now_utc", lambda: when)


# ---------------------------------------------------------------------------
# 1. Domain (Functional Core) unit tests
# ---------------------------------------------------------------------------


def test_blend_schedules_follow_the_blend_archive_calendar() -> None:
    archive = CadenceSpec(kind="blend", weekdays=(0, 3))
    cadence, lead_day = validate_cadence_and_lead_day(
        cadence_kind=None, cadence_weekdays=[5], lead_day=None, blend_cadence=archive
    )
    assert (cadence, lead_day) == (archive, CANONICAL_LEAD_DAY)


@pytest.mark.parametrize(
    ("blend", "kind", "weekdays", "lead_day"),
    [
        (True, "daily", None, None),
        (True, "blend", None, 15),
        (False, "blend", None, 45),
        (False, "weekly", [0, 3], 15),
        (False, "weekdays", [], 15),
    ],
)
def test_cadence_rules_refuse_invalid_combinations(blend, kind, weekdays, lead_day) -> None:
    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            cadence_kind=kind,
            cadence_weekdays=weekdays,
            lead_day=lead_day,
            blend_cadence=CadenceSpec(kind="blend", weekdays=(0, 3)) if blend else None,
        )


def test_standalone_cadence_dedupes_weekdays() -> None:
    cadence, lead = validate_cadence_and_lead_day(
        cadence_kind="weekdays", cadence_weekdays=[3, 0, 3], lead_day=30
    )
    assert (cadence, lead) == (CadenceSpec(kind="weekdays", weekdays=(0, 3)), 30)


def test_due_time_waits_for_each_sources_publish_lag() -> None:
    assert due_at(date(2026, 5, 14), "gfs") < due_at(date(2026, 5, 14), "ifs")
    assert due_at(date(2026, 5, 14), "gfs") > datetime(2026, 5, 14, tzinfo=UTC)


def test_pre_season_stepping_and_completion() -> None:
    # 2026-05-01 is a Friday; Mon/Thu cadence lands on May 4 and May 7.
    cadence = CadenceSpec(kind="blend", weekdays=(0, 3))
    end = date(2026, 5, 10)
    first = first_issue_date(date(2026, 5, 1), cadence, end)
    assert first == date(2026, 5, 4)
    assert following_issue_date(first, cadence, end) == date(2026, 5, 7)
    assert following_issue_date(date(2026, 5, 7), cadence, end) is None


def test_catchup_coalesces_missed_slots_to_the_latest_due_one() -> None:
    daily = CadenceSpec(kind="daily")
    offline_until = datetime(2026, 5, 14, 6, 0, tzinfo=UTC)
    assert resolve_catchup_target(
        date(2026, 5, 10), daily, init_source="gfs", now=offline_until, end_date=date(2026, 5, 31)
    ) == date(2026, 5, 14)
    before_publish = datetime(2026, 5, 14, 1, 0, tzinfo=UTC)
    assert (
        resolve_catchup_target(date(2026, 5, 14), daily, init_source="gfs", now=before_publish)
        is None
    )


def test_missing_data_goes_stale_after_48h() -> None:
    issue = date(2026, 5, 4)
    assert not is_missing_data_stale(
        issue, init_source="gfs", now=datetime(2026, 5, 5, 12, tzinfo=UTC)
    )
    assert is_missing_data_stale(issue, init_source="gfs", now=datetime(2026, 5, 6, 5, tzinfo=UTC))


def test_resource_estimate_flags_heavy_schedules() -> None:
    window = {
        "start_date": date(2026, 5, 1),
        "end_date": date(2026, 5, 31),
        "today": date(2026, 5, 1),
    }
    light = estimate_schedule_resources(
        model_ensembles=[False],
        lead_day=15,
        cadence=CadenceSpec(kind="weekly", weekdays=(0,)),
        **window,
    )
    heavy = estimate_schedule_resources(
        model_ensembles=[True], lead_day=45, cadence=CadenceSpec(kind="daily"), **window
    )
    assert not light.is_heavy and light.warning is None
    assert heavy.is_heavy and "Heavy GPU workload" in (heavy.warning or "")


# ---------------------------------------------------------------------------
# 2. Feature flag and authorization
# ---------------------------------------------------------------------------

_REGULAR = {"X-Forwarded-User": "alice", "X-Forwarded-Issuer": "test"}
_OTHER = {"X-Forwarded-User": "bob", "X-Forwarded-Issuer": "test"}
_ADMIN = {"X-Forwarded-User": "boss", "X-Forwarded-Issuer": "test"}


def _shared_deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "proxy")
    monkeypatch.setattr(settings, "admin_subjects", "boss")


async def _can_schedule(client: httpx.AsyncClient, headers: dict | None = None) -> bool:
    capability = (await client.get("/config/capabilities", headers=headers)).json()
    listed = await client.get("/forecast-schedules", headers=headers)
    assert listed.status_code == (200 if capability["forecast_scheduling"] else 404)
    return capability["forecast_scheduling"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("runner", "platform", "unsupported"),
    [("local", "osx-arm64", True), ("local", "linux-64", False), ("modal", "osx-arm64", False)],
)
async def test_forecast_platform_warning_follows_the_runner(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    runner: str,
    platform: str,
    unsupported: bool,
) -> None:
    monkeypatch.setattr(settings, "job_runner", runner)
    monkeypatch.setattr("ai_almanac.envs.manager._current_pixi_platform", lambda: platform)
    capability = (await client.get("/config/capabilities")).json()
    assert capability["local_forecast_unsupported"] is unsupported


@pytest.mark.asyncio
async def test_feature_flag_follows_its_audience(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await _can_schedule(client)  # A personal install's operator is an admin.
    monkeypatch.setattr(settings, "enable_forecasting", False)
    assert not await _can_schedule(client)

    monkeypatch.setattr(settings, "enable_forecasting", True)
    _shared_deployment(monkeypatch)
    assert not await _can_schedule(client, _REGULAR)
    assert await _can_schedule(client, _ADMIN)
    monkeypatch.setattr(settings, "forecast_scheduling_audience", "everyone")
    assert await _can_schedule(client, _REGULAR)
    monkeypatch.setattr(settings, "forecast_scheduling_audience", "off")
    assert not await _can_schedule(client, _ADMIN)


@pytest.mark.asyncio
async def test_other_users_schedules_are_not_found(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, create: CreateSchedule
) -> None:
    _shared_deployment(monkeypatch)
    monkeypatch.setattr(settings, "forecast_scheduling_audience", "everyone")
    sid = (await create(headers=_REGULAR))["id"]
    url = f"/forecast-schedules/{sid}"

    assert (await client.get(url, headers=_OTHER)).status_code == 404
    renamed = await client.patch(url, json={"name": "Mine"}, headers=_OTHER)
    fired = await client.post(f"{url}/run-now", json={"force": True}, headers=_OTHER)
    deleted = await client.delete(url, headers=_OTHER)
    assert [renamed.status_code, fired.status_code, deleted.status_code] == [404, 404, 404]
    assert (await client.get("/forecast-schedules", headers=_OTHER)).json() == []
    assert (await client.get(url, headers=_REGULAR)).json()["name"] == "Daily FuXi"


@pytest.mark.asyncio
async def test_internal_tick_endpoint_auth(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _shared_deployment(monkeypatch)
    monkeypatch.setattr(settings, "scheduler_tick_token", "secret-cron-token")
    tick = "/internal/scheduler/tick"

    response = await client.post(tick)

    assert response.status_code == 401
    response = await client.post(tick, headers=_REGULAR)
    assert response.status_code == 403
    response = await client.post(tick, headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
    ok = await client.post(tick, headers={"Authorization": "Bearer secret-cron-token"})
    assert ok.status_code == 200 and ok.json()["checked"] == 0
    response = await client.post(tick, headers=_ADMIN)
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# 3. API CRUD, preview, validation, source_forecast_id, and run-now
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_preview_and_crud_lifecycle(
    client: httpx.AsyncClient, create: CreateSchedule, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, BEFORE_MAY)
    window = {
        "models": ["src-fuxi"],
        "params": {"extent": "global"},
        "cadence_kind": "daily",
        "lead_day": 30,
    }
    preview = await client.post(
        "/forecast-schedules/preview",
        json={**window, "start_date": "2026-05-01", "end_date": "2026-05-10"},
    )
    assert preview.status_code == 200
    assert preview.json()["first_issue_date"] == "2026-05-01"
    assert preview.json()["resource_estimate"]["gpu_minutes_per_run"] > 0

    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
    ws = await workspaces.create_workspace(user["id"], "Ethiopia 2026")
    sid = (await create(workspace_id=ws["id"], **window))["id"]
    listed = await client.get("/forecast-schedules", params={"workspace_id": ws["id"]})
    assert [item["id"] for item in listed.json()] == [sid]
    assert (await client.get(f"/forecast-schedules/{sid}")).json()["recent_runs"] == []

    patched = await client.patch(
        f"/forecast-schedules/{sid}",
        json={
            "name": "Weekly FuXi",
            "status": "paused",
            "cadence_kind": "weekly",
            "cadence_weekdays": [0],
            "lead_day": 15,
        },
    )
    assert patched.status_code == 200
    assert {k: patched.json()[k] for k in ("name", "status", "cadence_kind", "lead_day")} == {
        "name": "Weekly FuXi",
        "status": "paused",
        "cadence_kind": "weekly",
        "lead_day": 15,
    }
    cleared = await client.patch(f"/forecast-schedules/{sid}", json={"end_date": None})
    assert cleared.json()["end_date"] is None

    deleted = await client.delete(f"/forecast-schedules/{sid}")
    assert deleted.status_code == 204
    assert (await client.get(f"/forecast-schedules/{sid}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"lead_day": 60},
        {"lead_day": 0},
        {"cadence_kind": "weekdays", "cadence_weekdays": [7]},
        {"cadence_kind": "weekly", "cadence_weekdays": [0, 3]},
        {"cadence_kind": "blend"},
        {"start_date": "2026-05-10", "end_date": "2026-05-01"},
        {"init_source": "era5"},
        {"name": "   "},
    ],
)
async def test_invalid_schedule_settings_are_unprocessable(
    client: httpx.AsyncClient, submitted: list[str], overrides: dict
) -> None:
    body = {
        "models": ["src-fuxi"],
        "params": {"extent": "global"},
        "cadence_kind": "daily",
        **overrides,
    }
    response = await client.post("/forecast-schedules", json=body)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_schedule_stays_inside_the_blends_issue_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, submitted: list[str]
) -> None:
    _freeze(monkeypatch, BEFORE_MAY)
    snapshot = {"blend_params": job_submission.blend_dates("08-01", "10-31", "08-10")}

    async def resolve(body, user_id):
        return job_submission.ForecastBasis(
            model_names=["fuxi"],
            forecast_model_ids=["fuxi"],
            sources_by_name={"fuxi": _fake_model_source()},
            window=job_submission._blend_window(snapshot, body.season),
            dataset_id="obs-1",
            region_id="ethiopia",
            blend_fields={"blend_id": body.blend_id, "blend_config_snapshot": snapshot},
            subject="This blend",
        )

    monkeypatch.setattr(job_submission, "resolve_forecast_basis", resolve)
    body = {
        "blend_id": "fall",
        "season": {"name": "Fall", "starts": "09-01", "ends": "11-30"},
        "season_year": 2026,
        "start_date": "2026-07-01",
        "end_date": "2026-11-30",
    }
    for path, status in (("/forecast-schedules/preview", 200), ("/forecast-schedules", 201)):
        response = await client.post(path, json=body)
        assert response.status_code == status, response.text
        result = response.json()
        assert (result["start_date"], result["end_date"]) == ("2026-09-01", "2026-10-31")
        for wrong_year in ({"start_date": "2025-09-01"}, {"end_date": "2027-10-31"}):
            rejected = await client.post(path, json={**body, **wrong_year})
            assert rejected.status_code == 422
            assert "season" in rejected.json()["detail"].lower()
    url = f"/forecast-schedules/{result['id']}"
    assert (await client.patch(url, json={"end_date": "2026-11-01"})).status_code == 422
    assert (await client.patch(url, json={"end_date": "2026-10-15"})).status_code == 200
    outside = await client.post(
        "/forecast-schedules/preview", json={**body, "start_date": "2026-11-01"}
    )
    assert outside.status_code == 422


@pytest.mark.asyncio
async def test_create_schedule_from_source_forecast_and_blend_lock(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, submitted: list[str]
) -> None:
    _freeze(monkeypatch, datetime(2026, 5, 5, tzinfo=UTC))
    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
        await conn.execute(
            sa.insert(jobs).values(
                id="fc-source-1",
                user_id=user["id"],
                dataset_id="obs-1",
                job_type="forecast",
                status="complete",
                config_json=json.dumps(
                    {
                        "blend_id": "blend-1",
                        "forecast_model_ids": ["fuxi"],
                        "init_source": "ifs",
                        "init_time": "12",
                        "season_year": 2026,
                        "season_plan": {
                            "season": 2026,
                            "runs": [{"member": "fuxi", "issue_dates": ["2026-05-04"]}],
                        },
                    }
                ),
                created_at="2026-05-04T18:00:00+00:00",
            )
        )

    created = await client.post("/forecast-schedules", json={"source_forecast_id": "fc-source-1"})
    assert created.status_code == 201
    sched = created.json()
    assert sched["name"] == "Kiremt 2026 — Ethiopia Blend"
    assert (sched["blend_id"], sched["init_source"]) == ("blend-1", "ifs")
    assert (sched["cadence_kind"], sched["lead_day"]) == ("blend", 45)
    # Already ran 2026-05-04 (Mon); the next blend slot is 2026-05-07 (Thu).
    assert sched["next_issue_date"] == "2026-05-07"

    url = f"/forecast-schedules/{sched['id']}"
    for change in (
        {"cadence_kind": "daily"},
        {"lead_day": 15},
        {"end_date": None},
        {"models": ["src-fuxi"]},
        {"extent": "global"},
    ):
        response = await client.patch(url, json=change)
        assert response.status_code == 422
    # A client echoing unset fields as null changes nothing a blend locks.
    response = await client.patch(url, json={"name": "Kiremt", "models": None, "extent": None})
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_run_now_guards_and_workspace_attachment(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    create: CreateSchedule,
    submitted: list[str],
    upstream: SimpleNamespace,
) -> None:
    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
    ws = await workspaces.create_workspace(user["id"], "Live Ops")
    sid = (await create(workspace_id=ws["id"]))["id"]
    _freeze(monkeypatch, datetime(2026, 5, 14, 6, 0, tzinfo=UTC))

    upstream.available = False
    not_ready = await client.post(f"/forecast-schedules/{sid}/run-now")
    assert not_ready.status_code == 409
    assert "not yet available" in not_ready.json()["detail"]

    forced = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    assert forced.status_code == 201
    job_id = forced.json()["forecast"]["id"]
    assert submitted == [job_id]
    assert forced.json()["schedule"]["active_job_id"] == job_id
    async with get_db() as conn:
        linked = (
            await conn.execute(
                sa.select(workspace_items.c.job_id).where(
                    workspace_items.c.workspace_id == ws["id"]
                )
            )
        ).scalar()
    assert linked == job_id
    workspace = (await client.get(f"/workspaces/{ws['id']}")).json()
    assert workspace["jobs"][0]["schedule_id"] == sid

    in_flight = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    assert in_flight.status_code == 409
    assert "already in progress" in in_flight.json()["detail"]


@pytest.mark.asyncio
async def test_run_now_after_a_failed_run_counts_the_failure(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, create: CreateSchedule
) -> None:
    sid = (await create())["id"]
    _freeze(monkeypatch, datetime(2026, 5, 14, 6, 0, tzinfo=UTC))
    first = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    await _set_job(first.json()["forecast"]["id"], status="failed", error="GPU OOM")

    again = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    assert again.status_code == 201
    assert again.json()["schedule"]["consecutive_failures"] == 1
    assert len((await client.get(f"/forecast-schedules/{sid}")).json()["recent_runs"]) == 2


@pytest.mark.asyncio
async def test_updating_a_scheduled_forecast_fires_its_schedule(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    create: CreateSchedule,
    submitted: list[str],
    upstream: SimpleNamespace,
) -> None:
    sid = (await create())["id"]
    _freeze(monkeypatch, datetime(2026, 5, 14, 6, 0, tzinfo=UTC))
    first = (await client.post(f"/forecast-schedules/{sid}/run-now")).json()["forecast"]["id"]
    await _set_job(first, status="complete")

    same_day = await client.post(f"/forecasts/{first}/refresh")
    assert same_day.status_code == 200
    assert same_day.json()["up_to_date"] is True

    _freeze(monkeypatch, datetime(2026, 5, 15, 6, 0, tzinfo=UTC))
    upstream.available = False
    waiting = await client.post(f"/forecasts/{first}/refresh")
    assert waiting.json()["up_to_date"] is True
    assert submitted == [first]

    upstream.available = True
    updated = await client.post(f"/forecasts/{first}/refresh")
    assert updated.status_code == 201
    new_id = updated.json()["forecast"]["id"]
    schedule = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert schedule["active_job_id"] == new_id
    assert schedule["last_job_id"] == new_id

    again = await client.post(f"/forecasts/{new_id}/refresh")
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_editing_keeps_a_pending_past_issue_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, create: CreateSchedule
) -> None:
    """Echoing the unchanged cadence on a rename must not skip a pending past issue date."""
    sched = await create(lead_day=30, start_date="2026-05-10")
    assert sched["next_issue_date"] == "2026-05-10"

    _freeze(monkeypatch, datetime(2026, 5, 14, 12, 0, tzinfo=UTC))
    patched = await client.patch(
        f"/forecast-schedules/{sched['id']}",
        json={"name": "Renamed", "cadence_kind": "daily", "lead_day": 30, "end_date": "2026-05-31"},
    )
    assert patched.status_code == 200
    assert patched.json()["next_issue_date"] == "2026-05-10"
    assert patched.json()["next_due_at"] == sched["next_due_at"]


@pytest.mark.asyncio
async def test_a_due_schedule_starts_its_first_run_when_created(
    create: CreateSchedule, submitted: list[str], upstream: SimpleNamespace
) -> None:
    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")
    assert submitted == [created["active_job_id"]]
    assert created["last_run_issue_date"] == "2026-05-14"
    assert created["next_issue_date"] == "2026-05-15"


@pytest.mark.asyncio
async def test_a_schedule_created_before_its_init_data_waits_for_it(
    create: CreateSchedule, submitted: list[str], upstream: SimpleNamespace
) -> None:
    upstream.available = False
    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")
    assert submitted == []
    assert created["active_job_id"] is None
    assert "Waiting for GFS 2026-05-14 00Z" in created["waiting_reason"]


@pytest.mark.asyncio
async def test_a_finished_run_stops_showing_as_running_without_a_tick(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")
    await _set_job(created["active_job_id"], status="complete")

    [listed] = (await client.get("/forecast-schedules")).json()
    assert listed["active_job_id"] is None
    assert listed["last_job_id"] == created["active_job_id"]


@pytest.mark.asyncio
async def test_opening_a_schedule_settles_its_finished_run(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")
    await _set_job(created["active_job_id"], status="failed", error="GPU OOM")

    opened = (await client.get(f"/forecast-schedules/{created['id']}")).json()

    assert opened["active_job_id"] is None
    assert (opened["consecutive_failures"], opened["last_error"]) == (1, "GPU OOM")


@pytest.mark.asyncio
async def test_a_schedule_whose_first_run_cant_be_submitted_is_still_created(
    create: CreateSchedule, monkeypatch: pytest.MonkeyPatch, upstream: SimpleNamespace
) -> None:
    async def refuse(job, user_id, **_):
        raise HTTPException(status_code=429, detail="You already have 10 runs in progress.")

    monkeypatch.setattr(job_submission, "submit_forecast_job", refuse)

    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")

    assert created["active_job_id"] is None
    assert created["consecutive_failures"] == 1
    assert created["last_error"] == "You already have 10 runs in progress."
    assert created["next_issue_date"] == "2026-05-14"


@pytest.mark.asyncio
async def test_a_schedule_is_still_created_when_checking_its_init_data_breaks(
    client: httpx.AsyncClient, create: CreateSchedule, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_check(init_source, issue_date, **_):
        raise RuntimeError("feed listing changed shape")

    monkeypatch.setattr(schedule_service, "init_data_available", broken_check)

    created = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")

    assert created["active_job_id"] is None
    assert created["next_issue_date"] == "2026-05-14"
    assert [s["id"] for s in (await client.get("/forecast-schedules")).json()] == [created["id"]]


@pytest.mark.asyncio
async def test_editing_the_models_source_and_area_changes_later_runs(
    client: httpx.AsyncClient, create: CreateSchedule
) -> None:
    sched = await create(start_date="2026-05-10")
    url = f"/forecast-schedules/{sched['id']}"

    response = await client.patch(
        url, json={"models": ["src-fuxi", "src-pangu"], "init_source": "ifs", "extent": "global"}
    )

    assert response.status_code == 200, response.text
    edited = response.json()
    assert edited["model_source_ids"] == ["src-fuxi", "src-pangu"]
    assert (edited["init_source"], edited["params"]["extent"]) == ("ifs", "global")
    assert edited["next_issue_date"] == "2026-05-10"
    assert edited["next_due_at"] == "2026-05-10T06:00:00+00:00"


@pytest.mark.asyncio
@pytest.mark.usefixtures("aifs2_only")
async def test_editing_to_a_source_the_models_cant_start_from_is_refused(
    client: httpx.AsyncClient, create: CreateSchedule
) -> None:
    sched = await create(init_source="ifs")
    url = f"/forecast-schedules/{sched['id']}"

    response = await client.patch(url, json={"init_source": "gfs"})

    assert response.status_code == 422
    assert "can't start from GFS" in response.json()["detail"]
    assert (await client.get(url)).json()["init_source"] == "ifs"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"models": ["src-fuxi", "src-fuxi"]}, "same model twice"),
        ({"extent": None}, "Choose your study area or Global"),
    ],
)
async def test_editing_a_schedule_into_one_that_cant_run_is_unprocessable(
    client: httpx.AsyncClient, create: CreateSchedule, change: dict, detail: str
) -> None:
    sched = await create()
    url = f"/forecast-schedules/{sched['id']}"

    response = await client.patch(url, json=change)

    assert response.status_code == 422
    assert detail in json.dumps(response.json()["detail"])
    unchanged = (await client.get(url)).json()
    assert (unchanged["model_source_ids"], unchanged["params"]["extent"]) == (
        ["src-fuxi"],
        "global",
    )


@pytest.mark.asyncio
async def test_changing_the_source_drops_the_old_sources_wait(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    upstream.available = False
    sched = await create(now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC), start_date="2026-05-14")
    assert "Waiting for GFS" in sched["waiting_reason"]

    edited = (
        await client.patch(f"/forecast-schedules/{sched['id']}", json={"init_source": "ifs"})
    ).json()

    assert (edited["waiting_reason"], edited["waiting_since"]) == (None, None)


# ---------------------------------------------------------------------------
# 4. Scheduler tick
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scheduler_tick_full_lifecycle_and_completion(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    sid = (await create(start_date="2026-05-14", end_date="2026-05-14"))["id"]
    url = f"/forecast-schedules/{sid}"

    upstream.available = False
    waiting = await _tick(14, 5)
    assert (waiting.checked, waiting.waiting, waiting.triggered) == (1, 1, 0)
    assert "Waiting for GFS 2026-05-14 00Z" in (await client.get(url)).json()["waiting_reason"]

    upstream.available = True
    assert (await _tick(14, 5, 15)).triggered == 1
    running = (await client.get(url)).json()
    assert running["waiting_reason"] is None
    assert running["next_issue_date"] is None
    assert running["status"] == "active"
    assert [run["id"] for run in running["recent_runs"]] == [running["active_job_id"]]

    await _set_job(running["active_job_id"], status="complete")
    assert (await _tick(14, 6)).completed == 1
    done = (await client.get(url)).json()
    assert (done["status"], done["active_job_id"]) == ("completed", None)


@pytest.mark.asyncio
async def test_scheduler_tick_fires_nothing_while_switched_off(
    create: CreateSchedule, upstream: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await create(start_date="2026-05-14", end_date="2026-05-14")

    monkeypatch.setattr(settings, "enable_forecasting", False)
    assert (await _tick(14, 5)).triggered == 0
    monkeypatch.setattr(settings, "enable_forecasting", True)
    monkeypatch.setattr(settings, "forecast_scheduling_audience", "off")
    assert (await _tick(14, 5)).triggered == 0

    monkeypatch.setattr(settings, "forecast_scheduling_audience", "admins")
    assert (await _tick(14, 5)).triggered == 1


@pytest.mark.asyncio
async def test_final_issue_date_failure_completes_with_the_error(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    sid = (await create(start_date="2026-05-14", end_date="2026-05-14"))["id"]
    await _tick(14, 5)
    job_id = (await client.get(f"/forecast-schedules/{sid}")).json()["active_job_id"]
    await _set_job(job_id, status="failed", error="GPU OOM")

    assert (await _tick(14, 6)).completed == 1
    done = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert (done["status"], done["active_job_id"]) == ("completed", None)
    assert "GPU OOM" in done["last_error"]


@pytest.mark.asyncio
async def test_scheduler_tick_auto_pauses_after_three_failures(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    sid = (await create(start_date="2026-05-10", end_date="2026-05-20"))["id"]
    for day in (10, 11, 12):
        assert (await _tick(day, 6)).triggered == 1
        job_id = (await client.get(f"/forecast-schedules/{sid}")).json()["active_job_id"]
        await _set_job(job_id, status="failed", error=f"GPU OOM on day {day}")
        settled = await _tick(day, 7)
    assert settled.paused == 1

    final = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert (final["status"], final["consecutive_failures"]) == ("paused", 3)
    assert "Auto-paused after 3 consecutive failures" in final["last_error"]


@pytest.mark.asyncio
async def test_scheduler_tick_skips_missing_data_after_48h(
    client: httpx.AsyncClient, create: CreateSchedule, upstream: SimpleNamespace
) -> None:
    sid = (await create(cadence_kind="weekly", cadence_weekdays=[0], start_date="2026-05-04"))["id"]
    upstream.available = False
    await _tick(6, 5)  # 49h after May 4's data was due
    after = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert after["next_issue_date"] == "2026-05-11"
    assert "Skipped 2026-05-04" in after["last_error"]
    assert after["waiting_reason"] is None


@pytest.mark.asyncio
async def test_concurrent_fires_submit_once(
    create: CreateSchedule, submitted: list[str], upstream: SimpleNamespace
) -> None:
    """The claim lease keeps two processes from submitting the same slot."""
    sid = (await create(start_date="2026-05-14", end_date="2026-05-20"))["id"]
    async with get_db() as conn:
        row = dict(
            (
                await conn.execute(
                    sa.select(forecast_schedules).where(forecast_schedules.c.id == sid)
                )
            )
            .mappings()
            .one()
        )
    clock = datetime(2026, 5, 14, 6, 0, tzinfo=UTC)
    outcomes = await asyncio.gather(
        schedule_service._process_due_schedule(dict(row), clock, {}),
        schedule_service._process_due_schedule(dict(row), clock, {}),
    )
    assert sorted(outcomes) == ["busy", "triggered"]
    assert len(submitted) == 1


@pytest.mark.asyncio
async def test_preview_packaged_live_model_without_archive(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, BEFORE_MAY)
    resp = await client.post(
        "/forecast-schedules/preview",
        json={
            "models": ["aifsens"],
            "params": {"extent": "global"},
            "init_source": "ifs",
            "cadence_kind": "daily",
            "start_date": "2027-05-01",
            "end_date": "2027-05-31",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["is_blend"] is False
    assert resp.json()["resource_estimate"]["warning"] is not None


@pytest.mark.asyncio
@pytest.mark.usefixtures("aifs2_only")
async def test_a_schedule_whose_model_cant_start_from_its_init_source_is_refused(
    client: httpx.AsyncClient, submitted: list[str]
) -> None:

    body = {
        "models": ["src-fuxi"],
        "params": {"extent": "global"},
        "cadence_kind": "daily",
        "init_source": "gfs",
    }
    response = await client.post("/forecast-schedules", json=body)

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "AIFS2 can't start from GFS (NOAA) data, which lacks fields its model needs. "
        "Schedule it from IFS (ECMWF) instead."
    )
    assert submitted == []


@pytest.mark.asyncio
@pytest.mark.parametrize("blend", [False, True])
async def test_schedule_preview_and_creation_agree_on_the_selected_season(
    client: httpx.AsyncClient, submitted: list[str], monkeypatch: pytest.MonkeyPatch, blend: bool
) -> None:
    _freeze(monkeypatch, datetime(2026, 12, 16, tzinfo=UTC))
    basis = (
        {"blend_id": "blend-1"}
        if blend
        else {
            "models": ["src-fuxi"],
            "params": {"extent": "global"},
            "cadence_kind": "weekly",
            "cadence_weekdays": [0],
        }
    )
    plan = {
        **basis,
        "season": KIREMT.model_dump(),
        "season_year": 2027,
        "start_date": "2027-05-01",
        "end_date": "2027-07-31",
    }
    for path in ("/forecast-schedules/preview", "/forecast-schedules"):
        for wrong in [
            {"start_date": "2026-05-01", "end_date": "2026-07-31"},
            {"end_date": "2028-07-31"},
            {"season_year": 2026, "start_date": "2026-05-01", "end_date": "2026-07-31"},
        ]:
            rejected = await client.post(path, json={**plan, **wrong})
            assert rejected.status_code == 422
            assert "season" in rejected.json()["detail"].lower()
    assert (await client.get("/forecast-schedules")).json() == []
    empty = {**plan, "end_date": "2027-05-02"}
    preview = (await client.post("/forecast-schedules/preview", json=empty)).json()
    assert preview["first_issue_date"] is None
    assert preview["resource_estimate"]["remaining_runs"] == 0
    assert (await client.post("/forecast-schedules", json=empty)).status_code == 422

    preview = (await client.post("/forecast-schedules/preview", json=plan)).json()
    assert preview["first_issue_date"] == "2027-05-03"
    assert not preview["starts_immediately"]
    assert preview["resource_estimate"]["remaining_runs"] == (26 if blend else 13)
    made = (await client.post("/forecast-schedules", json=plan)).json()
    assert made["next_issue_date"] == preview["first_issue_date"]
    assert submitted == []
    edited = await client.patch(
        f"/forecast-schedules/{made['id']}", json={"end_date": "2028-01-01"}
    )
    assert edited.status_code == 422


@pytest.mark.asyncio
async def test_preview_counts_the_one_immediate_catchup_and_remaining_dates(
    client: httpx.AsyncClient,
    submitted: list[str],
    upstream: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _freeze(monkeypatch, datetime(2027, 5, 18, 12, tzinfo=UTC))
    plan = {
        "models": ["src-fuxi"],
        "params": {"extent": "global"},
        "cadence_kind": "weekly",
        "cadence_weekdays": [0],
        "season": KIREMT.model_dump(),
        "season_year": 2027,
        "start_date": "2027-05-01",
        "end_date": "2027-05-31",
    }
    preview = (await client.post("/forecast-schedules/preview", json=plan)).json()
    assert preview["first_issue_date"] == "2027-05-17"
    assert preview["starts_immediately"]
    assert preview["resource_estimate"]["remaining_runs"] == 3
    saved = (await client.post("/forecast-schedules", json=plan)).json()
    assert saved["last_run_issue_date"] == preview["first_issue_date"]
    assert submitted == [saved["active_job_id"]]


@pytest.mark.asyncio
async def test_a_schedule_runs_over_a_season_that_runs_into_the_next_year(
    client: httpx.AsyncClient, create: CreateSchedule, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, datetime(2027, 1, 15, 6, 0, tzinfo=UTC))
    winter = {"name": "Winter", "starts": "12-01", "ends": "02-28"}
    window = {
        "models": ["src-fuxi"],
        "params": {"extent": "global"},
        "cadence_kind": "daily",
        "lead_day": 30,
        "season": winter,
        "start_date": "2027-01-15",
        "end_date": "2027-02-28",
    }

    preview = await client.post("/forecast-schedules/preview", json=window)
    made = await create(**window)

    assert preview.status_code == 200, preview.text
    assert preview.json()["first_issue_date"] == "2027-01-15"
    assert made["season_window"] == winter
    assert made["season_year"] == 2026
    legacy = {"start_date": window["start_date"], "season_window_json": winter, "season_year": None}
    with pytest.raises(schedule_service.ScheduleValidationError):
        schedule_service._edited_end_date(
            schedule_service.ScheduleUpdateRequest(end_date="2027-03-01"), legacy
        )
    response = await client.patch(
        f"/forecast-schedules/{made['id']}", json={"end_date": "2027-03-01"}
    )
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("day", ["0001-01-01", "9999-12-31"])
async def test_schedule_rejects_dates_outside_the_supported_calendar(client, day):
    for path in ("/forecast-schedules/preview", "/forecast-schedules"):
        response = await client.post(path, json={"models": ["src-fuxi"], "start_date": day})
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"][-1] == "start_date"
