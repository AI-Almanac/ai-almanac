"""Unit and integration tests for the Forecast Scheduling System."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import httpx
import pytest
import sqlalchemy as sa

from ai_almanac.server.db import get_db, get_or_create_user
from ai_almanac.server.services import forecast_schedules as schedule_service
from ai_almanac.server.services import job_submission, workspaces
from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    ForecastModel,
    ModelRun,
    SeasonPlan,
)
from ai_almanac.server.services.init_data_probe import (
    InitDataProbe,
    ProbeResult,
    gfs_init_url,
    ifs_init_url,
)
from ai_almanac.server.services.schedule_domain import (
    CadenceSpec,
    ScheduleValidationError,
    compute_next_due_at,
    estimate_schedule_resources,
    is_missing_data_stale,
    next_issue_date_after,
    next_issue_date_on_or_after,
    parse_init_time,
    resolve_catchup_target,
    validate_cadence_and_lead_day,
)
from ai_almanac.server.tables import forecast_schedules, jobs, workspace_items
from ai_almanac.settings import settings

# ---------------------------------------------------------------------------
# Helpers for integration tests
# ---------------------------------------------------------------------------


def _fake_model_source(
    source_id: str = "src-fuxi",
    name: str = "FuXi",
    forecast_model_id: str = "fuxi",
) -> dict:
    return {
        "id": source_id,
        "kind": "model",
        "name": name,
        "path": "/tmp/fake-fuxi",
        "region": "ethiopia",
        "status": "ready",
        "visibility": "shared",
        "owner_id": None,
        "metadata": {
            "forecast_model_id": forecast_model_id,
            "init_days": "0,3",
            "unit_cvt": 1.0,
        },
    }


def _stub_basis(
    monkeypatch: pytest.MonkeyPatch,
    *,
    is_blend: bool = False,
    model_id: str = "fuxi",
    source_id: str = "src-fuxi",
) -> None:
    """Stub forecast basis resolution so schedule tests don't need real NetCDF archives."""
    from ai_almanac.server.services.seasons import SeasonWindow

    source = _fake_model_source(source_id=source_id, name="FuXi", forecast_model_id=model_id)

    async def fake_resolve_basis(body, user_id):
        if body.blend_id is not None:
            return job_submission.ForecastBasis(
                model_names=["fuxi"],
                forecast_model_ids=["fuxi"],
                sources_by_name={"fuxi": source},
                window=body.season
                or SeasonWindow(
                    name="Kiremt",
                    onset_search_start="05-01",
                    reference_onset="06-01",
                    last_issue_date="07-31",
                ),
                dataset_id="obs-1",
                region_id="ethiopia",
                blend_fields={
                    "blend_id": body.blend_id,
                    "blend_config_snapshot": {"name": "Ethiopia Blend"},
                    "blend_day_level_completed_at": None,
                },
                subject="This blend",
            )
        return job_submission.ForecastBasis(
            model_names=["fuxi"],
            forecast_model_ids=["fuxi"],
            sources_by_name={"fuxi": source},
            window=body.season or SeasonWindow(),
            dataset_id=source_id,
            region_id="ethiopia",
            blend_fields={
                "blend_id": None,
                "blend_config_snapshot": None,
                "blend_day_level_completed_at": None,
                "model_source_ids": list(body.models or [source_id]),
            },
            subject="These models",
        )

    monkeypatch.setattr(job_submission, "resolve_forecast_basis", fake_resolve_basis)


def _stub_forecast_submission(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Stub build_forecast_job + submit_forecast_job to insert a real queued `jobs` row."""
    submitted: list[dict] = []

    async def fake_build(
        body,
        user_id,
        *,
        today=None,
        lead_day=None,
        issue_dates_override=None,
        schedule_id=None,
    ):
        target = today or date(2026, 5, 14)
        effective_dates = issue_dates_override or (target,)
        plan = SeasonPlan(
            season=target.year,
            init_source=body.params.init_source,
            lead_day=lead_day or CANONICAL_LEAD_DAY,
            runs=(
                ModelRun(
                    member="fuxi",
                    model=ForecastModel("fuxi", "FuXi", "base", None),
                    unit_cvt=1.0,
                    spatial_bounds=None,
                    issue_dates=effective_dates,
                ),
            ),
        )
        cfg = {
            "job_type": "forecast",
            "blend_id": body.blend_id,
            "model_source_ids": body.models,
            "forecast_model_ids": ["fuxi"],
            "init_source": body.params.init_source,
            "init_time": body.params.init_time,
            "season_plan": plan.to_dict(),
            "schedule_id": schedule_id,
        }
        return job_submission.ForecastJob(
            dataset_id="ds-1",
            run_id=body.run_id,
            plan=plan,
            config=cfg,
        )

    async def fake_submit(job, user_id, *, attribution=None):
        job_id = f"fc-job-{len(submitted) + 1}"
        now_iso = datetime.now(UTC).isoformat()
        async with get_db() as conn:
            await conn.execute(
                sa.insert(jobs).values(
                    id=job_id,
                    user_id=user_id,
                    dataset_id=job.dataset_id,
                    job_type="forecast",
                    status="queued",
                    config_json=json.dumps(job.config),
                    created_at=now_iso,
                )
            )
        submitted.append({"job_id": job_id, "job": job, "user_id": user_id})
        return job_submission.ForecastOut(
            id=job_id,
            blend_id=job.config.get("blend_id") or "",
            status="queued",
            forecast_model_ids=["fuxi"],
            init_time=job.config.get("init_time"),
            init_source=job.config.get("init_source") or "gfs",
            created_at=now_iso,
        )

    monkeypatch.setattr(job_submission, "build_forecast_job", fake_build)
    monkeypatch.setattr(job_submission, "submit_forecast_job", fake_submit)
    return submitted


class _StaticProbe(InitDataProbe):
    def __init__(self, available: bool) -> None:
        super().__init__()
        self.available = available
        self.calls: list[tuple[str, date, str]] = []

    async def _head(
        self, init_source: str, issue_date: date, init_time: str, url: str
    ) -> ProbeResult:
        self.calls.append((init_source, issue_date, init_time))
        return ProbeResult(
            available=self.available,
            init_source=init_source,
            issue_date=issue_date,
            init_time=init_time,
            url=url,
            status_code=200 if self.available else 404,
        )


# ---------------------------------------------------------------------------
# 1. Domain (Functional Core) unit tests
# ---------------------------------------------------------------------------


def test_blend_cadence_and_lead_day_are_locked() -> None:
    cadence, lead_day = validate_cadence_and_lead_day(
        is_blend=True,
        cadence_kind=None,
        cadence_weekdays=None,
        lead_day=None,
        blend_weekdays=(0, 3),
    )
    assert cadence == CadenceSpec(kind="blend", weekdays=(0, 3))
    assert lead_day == CANONICAL_LEAD_DAY

    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            is_blend=True,
            cadence_kind="daily",
            cadence_weekdays=None,
            lead_day=45,
        )

    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            is_blend=True,
            cadence_kind="blend",
            cadence_weekdays=None,
            lead_day=15,
        )


def test_standalone_cadence_and_lead_day_validation() -> None:
    cadence, lead = validate_cadence_and_lead_day(
        is_blend=False,
        cadence_kind="weekdays",
        cadence_weekdays=[3, 0, 3],
        lead_day=30,
    )
    assert cadence == CadenceSpec(kind="weekdays", weekdays=(0, 3))
    assert lead == 30

    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            is_blend=False,
            cadence_kind="blend",
            cadence_weekdays=None,
            lead_day=45,
        )

    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            is_blend=False,
            cadence_kind="daily",
            cadence_weekdays=None,
            lead_day=60,
        )

    with pytest.raises(ScheduleValidationError):
        validate_cadence_and_lead_day(
            is_blend=False,
            cadence_kind="weekly",
            cadence_weekdays=[0, 3],
            lead_day=15,
        )


def test_publish_delay_and_next_due_at() -> None:
    assert parse_init_time("00Z") == "00"
    assert parse_init_time("2026-05-14T12:00:00") == "12"
    assert compute_next_due_at(date(2026, 5, 14), "00", "gfs") == datetime(
        2026, 5, 14, 4, 0, tzinfo=UTC
    )
    assert compute_next_due_at(date(2026, 5, 14), "12", "ifs") == datetime(
        2026, 5, 14, 18, 0, tzinfo=UTC
    )


def test_pre_season_stepping_and_completion() -> None:
    # Mon=0, Thu=3; 2026-05-01 is Friday (weekday=4), first Mon is 2026-05-04
    cadence = CadenceSpec(kind="blend", weekdays=(0, 3))
    first = next_issue_date_on_or_after(date(2026, 5, 1), cadence, end_date=date(2026, 5, 10))
    assert first == date(2026, 5, 4)
    second = next_issue_date_after(first, cadence, end_date=date(2026, 5, 10))
    assert second == date(2026, 5, 7)
    third = next_issue_date_after(second, cadence, end_date=date(2026, 5, 10))
    assert third is None


def test_catchup_coalescing_after_downtime() -> None:
    cadence = CadenceSpec(kind="daily")
    # Offline from May 10 through May 14 06:00 UTC (GFS 00Z due at 04:00 UTC)
    catchup = resolve_catchup_target(
        date(2026, 5, 10),
        cadence,
        init_time="00",
        init_source="gfs",
        now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC),
        end_date=date(2026, 5, 31),
    )
    assert catchup is not None
    assert catchup.target_date == date(2026, 5, 14)
    assert catchup.skipped_dates == (
        date(2026, 5, 10),
        date(2026, 5, 11),
        date(2026, 5, 12),
        date(2026, 5, 13),
    )

    # Not yet due at 03:00 UTC (before 4h GFS publish lag)
    not_due = resolve_catchup_target(
        date(2026, 5, 14),
        cadence,
        init_time="00",
        init_source="gfs",
        now=datetime(2026, 5, 14, 3, 0, tzinfo=UTC),
    )
    assert not_due is None


def test_missing_data_staleness_after_48h_or_newer_slot() -> None:
    weekly = CadenceSpec(kind="weekly", weekdays=(0,))  # Mondays
    # May 4 2026 is Monday, GFS 00Z due at 04:00 UTC
    assert not is_missing_data_stale(
        date(2026, 5, 4),
        weekly,
        init_time="00",
        init_source="gfs",
        now=datetime(2026, 5, 5, 12, 0, tzinfo=UTC),
    )
    assert is_missing_data_stale(
        date(2026, 5, 4),
        weekly,
        init_time="00",
        init_source="gfs",
        now=datetime(2026, 5, 6, 5, 0, tzinfo=UTC),  # 49h past due
    )

    daily = CadenceSpec(kind="daily")
    # Only 25h past due, but next day's slot is already due
    assert is_missing_data_stale(
        date(2026, 5, 4),
        daily,
        init_time="00",
        init_source="gfs",
        now=datetime(2026, 5, 5, 5, 0, tzinfo=UTC),
    )


def test_resource_estimate_flags_heavy_schedules() -> None:
    light = estimate_schedule_resources(
        model_ensembles=[False],
        lead_day=15,
        cadence=CadenceSpec(kind="weekly", weekdays=(0,)),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
        today=date(2026, 5, 1),
    )
    assert not light.is_heavy
    assert light.warning is None

    heavy = estimate_schedule_resources(
        model_ensembles=[True],
        lead_day=45,
        cadence=CadenceSpec(kind="daily"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
        today=date(2026, 5, 1),
    )
    assert heavy.is_heavy
    assert heavy.warning is not None
    assert "Heavy GPU workload" in heavy.warning


# ---------------------------------------------------------------------------
# 2. Upstream Init Data Probe unit tests
# ---------------------------------------------------------------------------


def test_probe_url_construction() -> None:
    assert gfs_init_url(date(2026, 5, 14), "00") == (
        "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.20260514/00/atmos/gfs.t00z.pgrb2.0p25.f000"
    )
    assert ifs_init_url(date(2026, 5, 14), "12") == (
        "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/"
        "20260514/12z/ifs/0p25/oper/20260514120000-0h-oper-fc.grib2"
    )


@pytest.mark.asyncio
async def test_probe_http_status_and_per_tick_cache() -> None:
    requests_made: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_made.append(str(request.url))
        if "20260514" in str(request.url):
            return httpx.Response(200)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        probe = InitDataProbe(client=http_client)
        cache: dict = {}

        r1 = await probe.check("gfs", date(2026, 5, 14), "00", cache=cache)
        r2 = await probe.check("gfs", date(2026, 5, 14), "00", cache=cache)
        r3 = await probe.check("ifs", date(2026, 5, 15), "12", cache=cache)

    assert r1.available is True
    assert r2 == r1
    assert r3.available is False
    assert r3.status_code == 404
    assert len(requests_made) == 2  # r2 served from cache


# ---------------------------------------------------------------------------
# 3. Feature flags & capabilities tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_feature_flag_and_capabilities(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Personal mode + auto -> enabled
    monkeypatch.setattr(settings, "deployment_mode", "personal")
    monkeypatch.setattr(settings, "forecast_scheduling", "auto")
    resp = await client.get("/config/capabilities")
    assert resp.status_code == 200
    assert resp.json()["forecast_scheduling"] is True
    assert (await client.get("/forecast-schedules")).status_code == 200

    # Off -> capability False, router 404
    monkeypatch.setattr(settings, "forecast_scheduling", "off")
    resp = await client.get("/config/capabilities")
    assert resp.json()["forecast_scheduling"] is False
    assert (await client.get("/forecast-schedules")).status_code == 404

    # enable_forecasting=False overrides everything
    monkeypatch.setattr(settings, "forecast_scheduling", "everyone")
    monkeypatch.setattr(settings, "enable_forecasting", False)
    assert (await client.get("/config/capabilities")).json()["forecast_scheduling"] is False
    assert (await client.get("/forecast-schedules")).status_code == 404

    # Shared proxy mode: auto -> admin only
    monkeypatch.setattr(settings, "enable_forecasting", True)
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "proxy")
    monkeypatch.setattr(settings, "admin_subjects", "boss")
    monkeypatch.setattr(settings, "forecast_scheduling", "auto")

    regular_headers = {"X-Forwarded-User": "alice", "X-Forwarded-Issuer": "test"}
    admin_headers = {"X-Forwarded-User": "boss", "X-Forwarded-Issuer": "test"}

    assert (await client.get("/config/capabilities", headers=regular_headers)).json()[
        "forecast_scheduling"
    ] is False
    assert (await client.get("/forecast-schedules", headers=regular_headers)).status_code == 403

    assert (await client.get("/config/capabilities", headers=admin_headers)).json()[
        "forecast_scheduling"
    ] is True
    assert (await client.get("/forecast-schedules", headers=admin_headers)).status_code == 200

    # Explicit "everyone" allows regular users in shared mode
    monkeypatch.setattr(settings, "forecast_scheduling", "everyone")
    assert (await client.get("/forecast-schedules", headers=regular_headers)).status_code == 200


# ---------------------------------------------------------------------------
# 4. API CRUD, preview, source_forecast_id, and run-now tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_preview_and_crud_lifecycle(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch)

    # Preview standalone daily schedule
    preview = await client.post(
        "/forecast-schedules/preview",
        json={
            "models": ["src-fuxi"],
            "init_source": "gfs",
            "init_time": "00",
            "cadence_kind": "daily",
            "lead_day": 30,
            "start_date": "2026-05-01",
            "end_date": "2026-05-10",
        },
    )
    assert preview.status_code == 200
    pdata = preview.json()
    assert pdata["is_blend"] is False
    assert pdata["cadence_kind"] == "daily"
    assert pdata["lead_day"] == 30
    assert pdata["first_issue_date"] == "2026-05-01"
    assert pdata["resource_estimate"]["gpu_minutes_per_run"] > 0

    # Create workspace to attach schedule to
    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
    ws = await workspaces.create_workspace(user["id"], "Ethiopia 2026")

    # Create schedule
    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Daily FuXi",
            "workspace_id": ws["id"],
            "models": ["src-fuxi"],
            "init_source": "gfs",
            "init_time": "00",
            "cadence_kind": "daily",
            "lead_day": 30,
            "start_date": "2026-05-01",
            "end_date": "2026-05-10",
        },
    )
    assert created.status_code == 201
    sched = created.json()
    sid = sched["id"]
    assert sched["workspace_id"] == ws["id"]
    assert sched["status"] == "active"

    # List filtered by workspace_id
    listed = await client.get("/forecast-schedules", params={"workspace_id": ws["id"]})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [sid]

    # Get detail
    detail = await client.get(f"/forecast-schedules/{sid}")
    assert detail.status_code == 200
    assert detail.json()["recent_runs"] == []

    # Patch: pause, rename, update cadence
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
    assert patched.json()["name"] == "Weekly FuXi"
    assert patched.json()["status"] == "paused"
    assert patched.json()["cadence_kind"] == "weekly"
    assert patched.json()["lead_day"] == 15

    # Delete
    deleted = await client.delete(f"/forecast-schedules/{sid}")
    assert deleted.status_code == 204
    assert (await client.get(f"/forecast-schedules/{sid}")).status_code == 404


@pytest.mark.asyncio
async def test_create_schedule_from_source_forecast_id_and_blend_lock(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch, is_blend=True)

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
                        "blend_config_snapshot": {"name": "Ethiopia Blend"},
                    }
                ),
                created_at="2026-05-04T18:00:00+00:00",
            )
        )

    created = await client.post(
        "/forecast-schedules",
        json={"source_forecast_id": "fc-source-1"},
    )
    assert created.status_code == 201
    sched = created.json()
    assert sched["blend_id"] == "blend-1"
    assert sched["init_source"] == "ifs"
    assert sched["init_time"] == "12"
    assert sched["cadence_kind"] == "blend"
    assert sched["lead_day"] == 45
    # Already ran 2026-05-04 (Mon), next blend slot is 2026-05-07 (Thu)
    assert sched["next_issue_date"] == "2026-05-07"

    # Attempting to edit blend cadence is rejected
    bad_patch = await client.patch(
        f"/forecast-schedules/{sched['id']}",
        json={"cadence_kind": "daily"},
    )
    assert bad_patch.status_code == 400


@pytest.mark.asyncio
async def test_run_now_guards_and_workspace_attachment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch)
    submitted = _stub_forecast_submission(monkeypatch)

    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
    ws = await workspaces.create_workspace(user["id"], "Live Ops")

    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Ops FuXi",
            "workspace_id": ws["id"],
            "models": ["src-fuxi"],
            "cadence_kind": "daily",
            "start_date": "2026-05-01",
            "end_date": "2026-05-31",
        },
    )
    sid = created.json()["id"]

    # 1. Upstream data not ready -> 409
    monkeypatch.setattr(schedule_service, "InitDataProbe", lambda: _StaticProbe(available=False))
    monkeypatch.setattr(
        schedule_service, "_now_utc", lambda: datetime(2026, 5, 14, 6, 0, tzinfo=UTC)
    )
    not_ready = await client.post(f"/forecast-schedules/{sid}/run-now")
    assert not_ready.status_code == 409
    assert "not yet available" in not_ready.json()["detail"]

    # 2. Force=True bypasses upstream check -> 201 + workspace attachment
    forced = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    assert forced.status_code == 201
    job_id = forced.json()["forecast"]["id"]
    assert len(submitted) == 1
    assert forced.json()["schedule"]["active_job_id"] == job_id

    # Verify workspace attachment
    async with get_db() as conn:
        linked = (
            await conn.execute(
                sa.select(workspace_items.c.job_id).where(
                    workspace_items.c.workspace_id == ws["id"],
                    workspace_items.c.job_id == job_id,
                )
            )
        ).scalar()
    assert linked == job_id

    # 3. Calling run-now again while job is queued -> 409 in-flight guard
    in_flight = await client.post(f"/forecast-schedules/{sid}/run-now", json={"force": True})
    assert in_flight.status_code == 409
    assert "already in progress" in in_flight.json()["detail"]


# ---------------------------------------------------------------------------
# 5. Scheduler tick & internal endpoint tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scheduler_tick_full_lifecycle_and_completion(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch)
    _stub_forecast_submission(monkeypatch)

    async with get_db() as conn:
        user = await get_or_create_user(conn, external_id="local")
    ws = await workspaces.create_workspace(user["id"], "Tick Workspace")

    # Single-day window so it completes after running May 14
    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Final Day",
            "workspace_id": ws["id"],
            "models": ["src-fuxi"],
            "init_source": "gfs",
            "init_time": "00",
            "cadence_kind": "daily",
            "start_date": "2026-05-14",
            "end_date": "2026-05-14",
        },
    )
    sid = created.json()["id"]

    # Tick 1: Due at 04:00 UTC, probe returns not ready -> waiting warning set
    t1 = await schedule_service.run_scheduler_tick(
        probe=_StaticProbe(available=False),
        now=datetime(2026, 5, 14, 5, 0, tzinfo=UTC),
    )
    assert t1.checked == 1
    assert t1.waiting == 1
    assert t1.triggered == 0

    detail = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert detail["waiting_since"] is not None
    assert "Waiting for GFS 2026-05-14 00Z" in detail["waiting_reason"]

    # Tick 2: Probe returns ready -> submits job, clears waiting, advances next_issue_date=None
    t2 = await schedule_service.run_scheduler_tick(
        probe=_StaticProbe(available=True),
        now=datetime(2026, 5, 14, 5, 15, tzinfo=UTC),
    )
    assert t2.checked == 1
    assert t2.triggered == 1

    detail2 = (await client.get(f"/forecast-schedules/{sid}")).json()
    job_id = detail2["active_job_id"]
    assert job_id is not None
    assert detail2["waiting_reason"] is None
    assert detail2["next_issue_date"] is None
    assert detail2["status"] == "active"
    assert len(detail2["recent_runs"]) == 1

    # Tick 3: Job completes -> schedule reconciles and transitions to completed
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == job_id).values(status="complete"))
    t3 = await schedule_service.run_scheduler_tick(
        probe=_StaticProbe(available=True),
        now=datetime(2026, 5, 14, 6, 0, tzinfo=UTC),
    )
    assert t3.completed == 1
    detail3 = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert detail3["status"] == "completed"
    assert detail3["active_job_id"] is None


@pytest.mark.asyncio
async def test_scheduler_tick_auto_pauses_after_three_failures(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch)
    _stub_forecast_submission(monkeypatch)

    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Flaky Schedule",
            "models": ["src-fuxi"],
            "cadence_kind": "daily",
            "start_date": "2026-05-10",
            "end_date": "2026-05-20",
        },
    )
    sid = created.json()["id"]

    for day in (10, 11, 12):
        # Trigger run
        tick_run = await schedule_service.run_scheduler_tick(
            probe=_StaticProbe(available=True),
            now=datetime(2026, 5, day, 6, 0, tzinfo=UTC),
        )
        assert tick_run.triggered == 1
        row = (await client.get(f"/forecast-schedules/{sid}")).json()
        job_id = row["active_job_id"]
        async with get_db() as conn:
            await conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(status="failed", error=f"GPU OOM on day {day}")
            )
        # Reconcile failure
        tick_rec = await schedule_service.run_scheduler_tick(
            probe=_StaticProbe(available=True),
            now=datetime(2026, 5, day, 7, 0, tzinfo=UTC),
        )
        if day == 12:
            assert tick_rec.paused == 1

    final = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert final["status"] == "paused"
    assert final["consecutive_failures"] == 3
    assert "Auto-paused after 3 consecutive failures" in final["last_error"]


@pytest.mark.asyncio
async def test_scheduler_tick_skips_stale_missing_data_after_48h(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_basis(monkeypatch)
    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Weekly Stale",
            "models": ["src-fuxi"],
            "cadence_kind": "weekly",
            "cadence_weekdays": [0],  # Mondays: May 4, May 11
            "start_date": "2026-05-04",
            "end_date": "2026-05-31",
        },
    )
    sid = created.json()["id"]

    # 49h past May 4 04:00 UTC -> May 6 05:00 UTC
    await schedule_service.run_scheduler_tick(
        probe=_StaticProbe(available=False),
        now=datetime(2026, 5, 6, 5, 0, tzinfo=UTC),
    )
    after = (await client.get(f"/forecast-schedules/{sid}")).json()
    assert after["next_issue_date"] == "2026-05-11"
    assert "Skipped 2026-05-04" in after["last_error"]
    assert after["waiting_reason"] is None


@pytest.mark.asyncio
async def test_internal_tick_endpoint_auth(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "proxy")
    monkeypatch.setattr(settings, "admin_subjects", "admin-1")
    monkeypatch.setattr(settings, "scheduler_tick_token", "secret-cron-token")

    # Unauthenticated -> 401
    assert (await client.post("/internal/scheduler/tick")).status_code == 401

    # Non-admin user -> 403
    user_headers = {"X-Forwarded-User": "regular", "X-Forwarded-Issuer": "test"}
    assert (await client.post("/internal/scheduler/tick", headers=user_headers)).status_code == 403

    # Wrong bearer token -> 401
    assert (
        await client.post(
            "/internal/scheduler/tick", headers={"Authorization": "Bearer wrong-token"}
        )
    ).status_code == 401

    # Valid bearer token -> 200
    ok_token = await client.post(
        "/internal/scheduler/tick", headers={"Authorization": "Bearer secret-cron-token"}
    )
    assert ok_token.status_code == 200
    assert ok_token.json()["checked"] == 0

    # Admin user -> 200
    admin_headers = {"X-Forwarded-User": "admin-1", "X-Forwarded-Issuer": "test"}
    ok_admin = await client.post("/internal/scheduler/tick", headers=admin_headers)
    assert ok_admin.status_code == 200

    # Ensure table exists and is empty
    async with get_db() as conn:
        count = (
            await conn.execute(sa.select(sa.func.count()).select_from(forecast_schedules))
        ).scalar()
    assert count == 0


@pytest.mark.asyncio
async def test_preview_packaged_live_model_without_archive(client: httpx.AsyncClient) -> None:
    resp = await client.post(
        "/forecast-schedules/preview",
        json={
            "models": ["aifsens"],
            "init_source": "gfs",
            "init_time": "00",
            "cadence_kind": "daily",
            "lead_day": 45,
            "start_date": "2027-05-01",
            "end_date": "2027-05-31",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_blend"] is False
    assert data["cadence_kind"] == "daily"
    assert data["lead_day"] == 45
    assert data["resource_estimate"]["gpu_minutes_per_run"] > 0
    assert data["resource_estimate"]["warning"] is not None


@pytest.mark.asyncio
async def test_rename_preserves_pending_past_next_issue_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Echoing unchanged cadence/end_date on a rename must not skip a pending past issue date."""
    _stub_basis(monkeypatch)
    monkeypatch.setattr(
        schedule_service, "_now_utc", lambda: datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    )
    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Pending Watch",
            "models": ["src-fuxi"],
            "cadence_kind": "daily",
            "lead_day": 30,
            "start_date": "2026-05-10",
            "end_date": "2026-05-31",
        },
    )
    assert created.status_code == 201
    sched = created.json()
    assert sched["next_issue_date"] == "2026-05-10"
    orig_due = sched["next_due_at"]

    # Advance clock to May 14 while May 10 is still pending/waiting, then rename while echoing
    # the unchanged cadence_kind, lead_day, and end_date (as ScheduleDetail.svelte does).
    monkeypatch.setattr(
        schedule_service, "_now_utc", lambda: datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    )
    patched = await client.patch(
        f"/forecast-schedules/{sched['id']}",
        json={
            "name": "Renamed Pending Watch",
            "cadence_kind": "daily",
            "lead_day": 30,
            "end_date": "2026-05-31",
        },
    )
    assert patched.status_code == 200
    updated = patched.json()
    assert updated["name"] == "Renamed Pending Watch"
    assert updated["next_issue_date"] == "2026-05-10"
    assert updated["next_due_at"] == orig_due


@pytest.mark.asyncio
async def test_concurrent_tick_and_run_now_submit_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Atomic DB row claiming prevents double submission across concurrent ticks / run-now."""
    import asyncio

    _stub_basis(monkeypatch)
    submitted = _stub_forecast_submission(monkeypatch)

    created = await client.post(
        "/forecast-schedules",
        json={
            "name": "Race Test",
            "models": ["src-fuxi"],
            "cadence_kind": "daily",
            "start_date": "2026-05-14",
            "end_date": "2026-05-20",
        },
    )
    assert created.status_code == 201
    sid = created.json()["id"]

    # Simulate two independent workers (bypassing in-process _TICK_LOCK) reading the same due row
    # and calling _process_due_schedule concurrently.
    async with get_db() as conn:
        row = dict(
            (
                await conn.execute(
                    sa.select(forecast_schedules).where(forecast_schedules.c.id == sid)
                )
            )
            .mappings()
            .fetchone()
        )

    clock = datetime(2026, 5, 14, 6, 0, tzinfo=UTC)
    s1 = schedule_service.SchedulerTickOut()
    s2 = schedule_service.SchedulerTickOut()
    await asyncio.gather(
        schedule_service._process_due_schedule(
            dict(row), clock=clock, probe=_StaticProbe(available=True), probe_cache={}, summary=s1
        ),
        schedule_service._process_due_schedule(
            dict(row), clock=clock, probe=_StaticProbe(available=True), probe_cache={}, summary=s2
        ),
    )
    assert s1.triggered + s2.triggered == 1
    assert len(submitted) == 1
