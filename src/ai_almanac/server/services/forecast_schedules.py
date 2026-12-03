"""Forecast schedule CRUD, preview, manual trigger, and scheduler tick (Imperative Shell)."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ai_almanac.server.auth import AuthenticatedUser
from ai_almanac.server.db import get_db
from ai_almanac.server.services import job_submission, ledger, workspaces
from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    ArchiveLayout,
    ensemble_config,
)
from ai_almanac.server.services.init_data_probe import InitDataProbe, ProbeCacheKey, ProbeResult
from ai_almanac.server.services.job_manager import ACTIVE_STATUSES
from ai_almanac.server.services.job_submission import (
    ForecastCreate,
    ForecastOut,
    ForecastParams,
)
from ai_almanac.server.services.schedule_domain import (
    MAX_CONSECUTIVE_FAILURES,
    MISSING_DATA_TIMEOUT_HOURS,
    CadenceKind,
    CadenceSpec,
    InitTime,
    ResourceEstimate,
    ScheduleStatus,
    ScheduleValidationError,
    compute_next_due_at,
    describe_cadence,
    estimate_schedule_resources,
    is_missing_data_stale,
    next_issue_date_after,
    next_issue_date_on_or_after,
    parse_init_time,
    resolve_catchup_target,
    validate_cadence_and_lead_day,
)
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.tables import forecast_schedules, jobs, json_col
from ai_almanac.settings import forecast_model_by_id, get_packaged_forecast_models

logger = logging.getLogger(__name__)

_TICK_LOCK = asyncio.Lock()
_CLAIM_PREFIX = "claiming:"
_STALE_CLAIM_SECONDS = 600


def _is_stale_claim(updated_at: str | None, now_iso: str) -> bool:
    if not updated_at:
        return False
    age = (datetime.fromisoformat(now_iso) - datetime.fromisoformat(updated_at)).total_seconds()
    return age >= _STALE_CLAIM_SECONDS


async def _claim_schedule_for_submission(
    schedule_id: str, now_iso: str, *, require_active: bool = False
) -> str | None:
    """Atomically claim a schedule row across processes before submitting a job."""
    token = f"{_CLAIM_PREFIX}{uuid.uuid4()}"
    conditions = [
        forecast_schedules.c.id == schedule_id,
        forecast_schedules.c.active_job_id.is_(None),
    ]
    if require_active:
        conditions.append(forecast_schedules.c.status == "active")
    async with get_db() as conn:
        result = await conn.execute(
            sa.update(forecast_schedules)
            .where(*conditions)
            .values(active_job_id=token, updated_at=now_iso)
        )
    return token if result.rowcount and result.rowcount > 0 else None


async def _release_schedule_claim(schedule_id: str, claim_token: str, now_iso: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            sa.update(forecast_schedules)
            .where(
                forecast_schedules.c.id == schedule_id,
                forecast_schedules.c.active_job_id == claim_token,
            )
            .values(active_job_id=None, updated_at=now_iso)
        )


# ---------------------------------------------------------------------------
# API schemas
# ---------------------------------------------------------------------------


class SchedulePreviewRequest(BaseModel):
    source_forecast_id: str | None = None
    blend_id: str | None = None
    models: list[str] | None = None
    forecast_model_ids: list[str] | None = None
    init_source: str | None = None
    init_time: str | None = None
    cadence_kind: CadenceKind | None = None
    cadence_weekdays: list[int] | None = None
    lead_day: int | None = None
    season: SeasonWindow | None = None
    season_year: int | None = Field(default=None, ge=1900, le=2200)
    start_date: date | None = None
    end_date: date | None = None
    params: ForecastParams | None = None


class ScheduleCreateRequest(SchedulePreviewRequest):
    name: str | None = None
    workspace_id: str | None = None


class ScheduleUpdateRequest(BaseModel):
    name: str | None = None
    status: Literal["active", "paused"] | None = None
    cadence_kind: CadenceKind | None = None
    cadence_weekdays: list[int] | None = None
    lead_day: int | None = None
    end_date: date | None = None
    clear_end_date: bool = False


class SchedulePreviewOut(BaseModel):
    is_blend: bool
    cadence_kind: CadenceKind
    cadence_weekdays: list[int]
    cadence_description: str
    lead_day: int
    init_source: str
    init_time: InitTime
    start_date: str
    end_date: str | None = None
    first_issue_date: str | None = None
    first_due_at: str | None = None
    resource_estimate: ResourceEstimate


class ScheduleRunSummary(BaseModel):
    job_id: str
    status: str
    created_at: str
    completed_at: str | None = None
    error: str | None = None


class ScheduleOut(BaseModel):
    id: str
    user_id: str
    workspace_id: str | None = None
    name: str
    status: ScheduleStatus
    source_forecast_id: str | None = None
    blend_id: str | None = None
    model_source_ids: list[str] | None = None
    init_source: str
    init_time: str
    cadence_kind: CadenceKind
    cadence_weekdays: list[int]
    cadence_description: str
    lead_day: int
    season_window: dict | None = None
    season_year: int | None = None
    start_date: str
    end_date: str | None = None
    params: dict
    next_issue_date: str | None = None
    next_due_at: str | None = None
    active_job_id: str | None = None
    last_job_id: str | None = None
    last_run_issue_date: str | None = None
    last_checked_at: str | None = None
    waiting_since: str | None = None
    waiting_reason: str | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    created_at: str
    updated_at: str
    resource_estimate: ResourceEstimate | None = None


class ScheduleDetailOut(ScheduleOut):
    recent_runs: list[ScheduleRunSummary] = []


class RunNowRequest(BaseModel):
    force: bool = False


class RunNowOut(BaseModel):
    schedule: ScheduleOut
    forecast: ForecastOut


class SchedulerTickOut(BaseModel):
    checked: int = 0
    triggered: int = 0
    waiting: int = 0
    completed: int = 0
    paused: int = 0
    errors: int = 0


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ResolvedScheduleSpec:
    name: str
    source_forecast_id: str | None
    blend_id: str | None
    model_source_ids: list[str] | None
    forecast_model_ids: list[str] | None
    init_source: str
    init_time: InitTime
    cadence: CadenceSpec
    lead_day: int
    season_window: SeasonWindow | None
    season_year: int | None
    start_date: date
    end_date: date | None
    params_dict: dict
    last_run_issue_date: date | None
    first_issue_date: date | None
    first_due_at: datetime | None
    resource_estimate: ResourceEstimate


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _cadence_from_row(row: dict) -> CadenceSpec:
    params = json_col(row.get("params_json"), {})
    weekdays = tuple(json_col(row.get("cadence_weekdays"), []) or [])
    month_days = tuple(params.get("cadence_month_days") or ())
    return CadenceSpec(kind=row["cadence_kind"], weekdays=weekdays, month_days=month_days)


def _row_to_out(row: dict, *, resource_estimate: ResourceEstimate | None = None) -> ScheduleOut:
    cadence = _cadence_from_row(row)
    return ScheduleOut(
        id=row["id"],
        user_id=row["user_id"],
        workspace_id=row.get("workspace_id"),
        name=row["name"],
        status=row["status"],
        source_forecast_id=row.get("source_forecast_id"),
        blend_id=row.get("blend_id"),
        model_source_ids=json_col(row.get("model_source_ids"), None),
        init_source=row["init_source"],
        init_time=row["init_time"],
        cadence_kind=row["cadence_kind"],
        cadence_weekdays=list(cadence.weekdays),
        cadence_description=describe_cadence(cadence, row["lead_day"]),
        lead_day=row["lead_day"],
        season_window=json_col(row.get("season_window_json"), None),
        season_year=row.get("season_year"),
        start_date=row["start_date"],
        end_date=row.get("end_date"),
        params=json_col(row.get("params_json"), {}),
        next_issue_date=row.get("next_issue_date"),
        next_due_at=row.get("next_due_at"),
        active_job_id=row.get("active_job_id"),
        last_job_id=row.get("last_job_id"),
        last_run_issue_date=row.get("last_run_issue_date"),
        last_checked_at=row.get("last_checked_at"),
        waiting_since=row.get("waiting_since"),
        waiting_reason=row.get("waiting_reason"),
        last_error=row.get("last_error"),
        consecutive_failures=row.get("consecutive_failures") or 0,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        resource_estimate=resource_estimate,
    )


async def _load_source_forecast(forecast_id: str, user_id: str) -> tuple[dict, dict]:
    async with get_db() as conn:
        row = (
            (
                await conn.execute(
                    sa.select(jobs).where(jobs.c.id == forecast_id, jobs.c.job_type == "forecast")
                )
            )
            .mappings()
            .fetchone()
        )
    if not row or (
        row["user_id"] != user_id and (row["visibility"] or "private") not in ("shared", "example")
    ):
        raise HTTPException(status_code=404, detail=f"Unknown forecast: {forecast_id!r}")
    cfg = json.loads(row["config_json"] or "{}")
    return dict(row), cfg


def _extract_last_issue_date_from_cfg(cfg: dict) -> date | None:
    plan = cfg.get("season_plan")
    if not isinstance(plan, dict):
        return None
    dates: list[date] = []
    for run in plan.get("runs") or []:
        for raw in run.get("issue_dates") or []:
            try:
                dates.append(date.fromisoformat(raw))
            except ValueError:
                continue
    return max(dates) if dates else None


def _model_ensembles(basis: job_submission.ForecastBasis) -> list[bool]:
    registry = get_packaged_forecast_models()
    ensembles: list[bool] = []
    for name in basis.forecast_model_ids:
        member = job_submission.blend_member(name, basis.sources_by_name.get(name) or {})
        entry = forecast_model_by_id(registry, member.forecast_model_id)
        ensembles.append(bool(entry and ensemble_config(entry) is not None))
    return ensembles


def _blend_archive_cadence(
    basis: job_submission.ForecastBasis,
) -> tuple[tuple[int, ...], tuple[str, ...]]:
    weekdays: set[int] = set()
    month_days: set[str] = set()
    for name in basis.forecast_model_ids:
        source = basis.sources_by_name.get(name) or {}
        layout = ArchiveLayout.parse(source.get("metadata") or {})
        weekdays.update(layout.init_weekdays)
        month_days.update(layout.init_month_days)
    return tuple(sorted(weekdays)), tuple(sorted(month_days))


async def _resolve_spec(
    body: SchedulePreviewRequest,
    user_id: str,
    *,
    today: date,
) -> _ResolvedScheduleSpec:
    blend_id = body.blend_id
    model_source_ids = body.models
    forecast_model_ids = body.forecast_model_ids
    season_window_input = body.season
    season_year = body.season_year
    raw_init_source = body.init_source
    raw_init_time = body.init_time
    base_params = body.params
    last_run_issue_date: date | None = None
    default_name: str | None = None

    if body.source_forecast_id:
        _, cfg = await _load_source_forecast(body.source_forecast_id, user_id)
        blend_id = blend_id or cfg.get("blend_id") or None
        if blend_id is None and model_source_ids is None:
            model_source_ids = cfg.get("model_source_ids") or None
        if forecast_model_ids is None and blend_id is not None:
            forecast_model_ids = cfg.get("forecast_model_ids") or None
        if raw_init_source is None:
            raw_init_source = cfg.get("init_source") or "gfs"
        if raw_init_time is None:
            raw_init_time = cfg.get("init_time")
        if season_window_input is None and (cfg.get("season_window") or cfg.get("season")):
            season_window_input = SeasonWindow.model_validate(
                cfg.get("season_window") or cfg.get("season")
            )
        if season_year is None:
            season_year = cfg.get("season_year") or (cfg.get("season_plan") or {}).get("season")
        if base_params is None:
            base_params = job_submission._saved_forecast_params(cfg)
        last_run_issue_date = _extract_last_issue_date_from_cfg(cfg)
        blend_snap = cfg.get("blend_config_snapshot") or {}
        if blend_snap.get("name"):
            default_name = f"{blend_snap['name']} Schedule"

    params_obj = base_params or ForecastParams()
    init_source = (raw_init_source or params_obj.init_source or "gfs").strip().lower()
    try:
        init_time = parse_init_time(
            raw_init_time if raw_init_time is not None else params_obj.init_time
        )
    except ScheduleValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        fc_params = ForecastParams(
            init_source=init_source,
            init_time=init_time,
            lead_hours=params_obj.lead_hours,
            variables=params_obj.variables,
            max_issue_dates=params_obj.max_issue_dates,
        )
        fc_create = ForecastCreate(
            blend_id=blend_id,
            models=model_source_ids if blend_id is None else None,
            forecast_model_ids=forecast_model_ids if blend_id is not None else None,
            params=fc_params,
            season_year=season_year,
            season=season_window_input,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    basis = await job_submission.resolve_forecast_basis(fc_create, user_id)
    blockers = basis.blockers()
    if blockers:
        raise HTTPException(
            status_code=400,
            detail=f"{basis.subject} cannot run as a live forecast. " + " ".join(blockers),
        )

    is_blend = blend_id is not None
    blend_weekdays, blend_month_days = _blend_archive_cadence(basis) if is_blend else ((), ())

    resolved_season_year = season_year or today.year
    if is_blend:
        default_start, default_end = basis.window.issue_dates_in(resolved_season_year)
        start_date = body.start_date or default_start
        end_date = body.end_date or default_end
    else:
        start_date = body.start_date or today
        end_date = body.end_date

    if end_date is not None and end_date < start_date:
        raise HTTPException(
            status_code=400,
            detail=f"end_date ({end_date.isoformat()}) cannot be before start_date ({start_date.isoformat()}).",
        )

    try:
        cadence, lead_day = validate_cadence_and_lead_day(
            is_blend=is_blend,
            cadence_kind=body.cadence_kind,
            cadence_weekdays=body.cadence_weekdays,
            lead_day=body.lead_day,
            blend_weekdays=blend_weekdays,
            blend_month_days=blend_month_days,
            default_weekday=start_date.weekday(),
        )
    except ScheduleValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if last_run_issue_date is not None and last_run_issue_date >= start_date:
        first_issue = next_issue_date_after(last_run_issue_date, cadence, end_date=end_date)
    else:
        first_issue = next_issue_date_on_or_after(start_date, cadence, end_date=end_date)

    first_due = (
        compute_next_due_at(first_issue, init_time, init_source)
        if first_issue is not None
        else None
    )

    estimate = estimate_schedule_resources(
        model_ensembles=_model_ensembles(basis),
        lead_day=lead_day,
        cadence=cadence,
        start_date=start_date,
        end_date=end_date,
        today=today,
    )

    params_dict = fc_params.model_dump(mode="json")
    if forecast_model_ids is not None:
        params_dict["forecast_model_ids"] = list(forecast_model_ids)
    if cadence.month_days:
        params_dict["cadence_month_days"] = list(cadence.month_days)

    if not default_name:
        if is_blend:
            blend_snap = basis.blend_fields.get("blend_config_snapshot") or {}
            label = blend_snap.get("name") or f"Blend {blend_id[:8]}"
            default_name = f"{basis.window.name} {resolved_season_year} — {label}"
        else:
            default_name = f"Forecast Schedule — {', '.join(basis.forecast_model_ids)}"

    return _ResolvedScheduleSpec(
        name=default_name,
        source_forecast_id=body.source_forecast_id,
        blend_id=blend_id,
        model_source_ids=list(model_source_ids) if model_source_ids else None,
        forecast_model_ids=list(forecast_model_ids) if forecast_model_ids else None,
        init_source=init_source,
        init_time=init_time,
        cadence=cadence,
        lead_day=lead_day,
        season_window=basis.window if (is_blend or season_window_input is not None) else None,
        season_year=resolved_season_year if (is_blend or season_year is not None) else None,
        start_date=start_date,
        end_date=end_date,
        params_dict=params_dict,
        last_run_issue_date=last_run_issue_date,
        first_issue_date=first_issue,
        first_due_at=first_due,
        resource_estimate=estimate,
    )


async def _get_owned_schedule(schedule_id: str, user: AuthenticatedUser) -> dict:
    async with get_db() as conn:
        row = (
            (
                await conn.execute(
                    sa.select(forecast_schedules).where(forecast_schedules.c.id == schedule_id)
                )
            )
            .mappings()
            .fetchone()
        )
    if not row or (row["user_id"] != user.id and not user.is_admin):
        raise HTTPException(status_code=404, detail=f"Unknown forecast schedule: {schedule_id!r}")
    return dict(row)


async def _recent_runs_for_schedule(row: dict, limit: int = 20) -> list[ScheduleRunSummary]:
    schedule_id = row["id"]
    known_ids = {jid for jid in (row.get("active_job_id"), row.get("last_job_id")) if jid}
    async with get_db() as conn:
        job_rows = (
            (
                await conn.execute(
                    sa.select(
                        jobs.c.id,
                        jobs.c.status,
                        jobs.c.created_at,
                        jobs.c.completed_at,
                        jobs.c.error,
                        jobs.c.config_json,
                    )
                    .where(jobs.c.user_id == row["user_id"], jobs.c.job_type == "forecast")
                    .order_by(jobs.c.created_at.desc())
                    .limit(200)
                )
            )
            .mappings()
            .fetchall()
        )
    runs: list[ScheduleRunSummary] = []
    for jr in job_rows:
        cfg = json.loads(jr["config_json"] or "{}")
        if cfg.get("schedule_id") == schedule_id or jr["id"] in known_ids:
            runs.append(
                ScheduleRunSummary(
                    job_id=jr["id"],
                    status=jr["status"],
                    created_at=jr["created_at"],
                    completed_at=jr["completed_at"],
                    error=jr["error"],
                )
            )
            if len(runs) >= limit:
                break
    return runs


async def _submit_for_schedule(
    row: dict,
    *,
    target_issue_date: date,
) -> ForecastOut:
    params_raw = json_col(row.get("params_json"), {})
    fc_params = ForecastParams(
        init_source=row["init_source"],
        init_time=row["init_time"],
        lead_hours=params_raw.get("lead_hours"),
        variables=params_raw.get("variables"),
        max_issue_dates=params_raw.get("max_issue_dates"),
    )
    window_raw = json_col(row.get("season_window_json"), None)
    season_window = SeasonWindow.model_validate(window_raw) if window_raw else None
    is_blend = bool(row.get("blend_id"))

    fc_create = ForecastCreate(
        blend_id=row.get("blend_id") or None,
        models=json_col(row.get("model_source_ids"), None) if not is_blend else None,
        forecast_model_ids=params_raw.get("forecast_model_ids") if is_blend else None,
        params=fc_params,
        season_year=row.get("season_year"),
        season=season_window,
    )

    job = await job_submission.build_forecast_job(
        fc_create,
        row["user_id"],
        today=target_issue_date,
        lead_day=CANONICAL_LEAD_DAY if is_blend else row["lead_day"],
        issue_dates_override=None if is_blend else (target_issue_date,),
        schedule_id=row["id"],
    )
    forecast = await job_submission.submit_forecast_job(
        job,
        row["user_id"],
        attribution=ledger.Attribution.by_user(row["user_id"]),
    )
    if row.get("workspace_id"):
        try:
            await workspaces.link_job(row["workspace_id"], forecast.id)
        except workspaces.WorkspaceError as exc:
            logger.warning(
                "Could not attach scheduled forecast %s to workspace %s: %s",
                forecast.id,
                row["workspace_id"],
                exc,
            )
    return forecast


# ---------------------------------------------------------------------------
# Public CRUD & actions
# ---------------------------------------------------------------------------


async def preview_schedule(
    body: SchedulePreviewRequest,
    user: AuthenticatedUser,
    *,
    today: date | None = None,
) -> SchedulePreviewOut:
    resolved = await _resolve_spec(body, user.id, today=today or _now_utc().date())
    return SchedulePreviewOut(
        is_blend=resolved.blend_id is not None,
        cadence_kind=resolved.cadence.kind,
        cadence_weekdays=list(resolved.cadence.weekdays),
        cadence_description=describe_cadence(resolved.cadence, resolved.lead_day),
        lead_day=resolved.lead_day,
        init_source=resolved.init_source,
        init_time=resolved.init_time,
        start_date=resolved.start_date.isoformat(),
        end_date=resolved.end_date.isoformat() if resolved.end_date else None,
        first_issue_date=resolved.first_issue_date.isoformat()
        if resolved.first_issue_date
        else None,
        first_due_at=resolved.first_due_at.isoformat() if resolved.first_due_at else None,
        resource_estimate=resolved.resource_estimate,
    )


async def create_schedule(
    body: ScheduleCreateRequest,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> ScheduleOut:
    clock = now or _now_utc()
    if body.workspace_id:
        workspace = await workspaces.get_workspace(body.workspace_id, user.id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found")

    resolved = await _resolve_spec(body, user.id, today=clock.date())
    if resolved.first_issue_date is None:
        raise HTTPException(
            status_code=400,
            detail="No scheduled issue dates fall within the configured start_date and end_date.",
        )

    name = (body.name or resolved.name).strip()
    if not name:
        raise HTTPException(status_code=400, detail="Schedule name cannot be empty.")

    now_iso = clock.isoformat()
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user.id,
        "workspace_id": body.workspace_id,
        "name": name[:160],
        "status": "active",
        "source_forecast_id": resolved.source_forecast_id,
        "blend_id": resolved.blend_id,
        "model_source_ids": resolved.model_source_ids,
        "init_source": resolved.init_source,
        "init_time": resolved.init_time,
        "cadence_kind": resolved.cadence.kind,
        "cadence_weekdays": list(resolved.cadence.weekdays),
        "lead_day": resolved.lead_day,
        "season_window_json": resolved.season_window.model_dump()
        if resolved.season_window
        else None,
        "season_year": resolved.season_year,
        "start_date": resolved.start_date.isoformat(),
        "end_date": resolved.end_date.isoformat() if resolved.end_date else None,
        "params_json": resolved.params_dict,
        "next_issue_date": resolved.first_issue_date.isoformat(),
        "next_due_at": resolved.first_due_at.isoformat() if resolved.first_due_at else None,
        "active_job_id": None,
        "last_job_id": body.source_forecast_id,
        "last_run_issue_date": (
            resolved.last_run_issue_date.isoformat() if resolved.last_run_issue_date else None
        ),
        "last_checked_at": None,
        "waiting_since": None,
        "waiting_reason": None,
        "last_error": None,
        "consecutive_failures": 0,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    async with get_db() as conn:
        await conn.execute(sa.insert(forecast_schedules).values(**row))
    return _row_to_out(row, resource_estimate=resolved.resource_estimate)


async def list_schedules(
    user: AuthenticatedUser, *, workspace_id: str | None = None
) -> list[ScheduleOut]:
    query = sa.select(forecast_schedules).where(forecast_schedules.c.user_id == user.id)
    if workspace_id is not None:
        query = query.where(forecast_schedules.c.workspace_id == workspace_id)
    query = query.order_by(forecast_schedules.c.created_at.desc())
    async with get_db() as conn:
        rows = [dict(r) for r in (await conn.execute(query)).mappings().fetchall()]
    return [_row_to_out(row) for row in rows]


async def get_schedule(schedule_id: str, user: AuthenticatedUser) -> ScheduleDetailOut:
    row = await _get_owned_schedule(schedule_id, user)
    recent_runs = await _recent_runs_for_schedule(row)
    return ScheduleDetailOut(**_row_to_out(row).model_dump(), recent_runs=recent_runs)


async def update_schedule(
    schedule_id: str,
    body: ScheduleUpdateRequest,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> ScheduleOut:
    clock = now or _now_utc()
    row = await _get_owned_schedule(schedule_id, user)
    is_blend = bool(row.get("blend_id"))
    updates: dict = {}

    if body.name is not None:
        cleaned = body.name.strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="Schedule name cannot be empty.")
        updates["name"] = cleaned[:160]

    old_cadence = _cadence_from_row(row)
    cadence = old_cadence
    old_lead_day = row["lead_day"]
    cadence_requested = (
        body.cadence_kind is not None
        or body.cadence_weekdays is not None
        or body.lead_day is not None
    )
    cadence_changed = False
    if cadence_requested:
        if is_blend:
            # Allow idempotent saves that echo the unchanged blend cadence/lead_day.
            echoed_same = (
                (body.cadence_kind is None or body.cadence_kind == old_cadence.kind)
                and (
                    body.cadence_weekdays is None
                    or tuple(sorted(set(body.cadence_weekdays))) == old_cadence.weekdays
                )
                and (body.lead_day is None or body.lead_day == old_lead_day)
            )
            if not echoed_same:
                raise HTTPException(
                    status_code=400,
                    detail="Blend-backed schedules cannot change cadence or lead_day.",
                )
        else:
            try:
                cadence, lead_day = validate_cadence_and_lead_day(
                    is_blend=False,
                    cadence_kind=body.cadence_kind or row["cadence_kind"],
                    cadence_weekdays=(
                        body.cadence_weekdays
                        if body.cadence_weekdays is not None
                        else list(old_cadence.weekdays)
                    ),
                    lead_day=body.lead_day if body.lead_day is not None else old_lead_day,
                )
            except ScheduleValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if cadence.kind != old_cadence.kind or cadence.weekdays != old_cadence.weekdays:
                updates["cadence_kind"] = cadence.kind
                updates["cadence_weekdays"] = list(cadence.weekdays)
                cadence_changed = True
            if lead_day != old_lead_day:
                updates["lead_day"] = lead_day

    start_d = date.fromisoformat(row["start_date"])
    old_end_d = date.fromisoformat(row["end_date"]) if row.get("end_date") else None
    end_d = old_end_d
    end_changed = False
    if body.clear_end_date:
        if is_blend:
            raise HTTPException(
                status_code=400,
                detail="Blend-backed schedules require a season end_date.",
            )
        end_d = None
        if old_end_d is not None:
            updates["end_date"] = None
            end_changed = True
    elif body.end_date is not None:
        if body.end_date < start_d:
            raise HTTPException(
                status_code=400,
                detail="end_date cannot be before start_date.",
            )
        end_d = body.end_date
        if end_d != old_end_d:
            updates["end_date"] = end_d.isoformat()
            end_changed = True

    resuming = body.status == "active" and row["status"] != "active"
    if body.status == "paused":
        updates["status"] = "paused"
        updates["waiting_since"] = None
        updates["waiting_reason"] = None
    elif resuming or cadence_changed or end_changed:
        existing_next = (
            date.fromisoformat(row["next_issue_date"]) if row.get("next_issue_date") else None
        )
        if not resuming and not cadence_changed and end_changed and existing_next is not None:
            nxt = existing_next if (end_d is None or existing_next <= end_d) else None
        else:
            if cadence_changed and existing_next is not None and not resuming:
                anchor = max(start_d, min(existing_next, clock.date()))
            else:
                anchor = max(start_d, clock.date())
            if row.get("last_run_issue_date"):
                last_d = date.fromisoformat(row["last_run_issue_date"])
                if last_d >= anchor:
                    nxt = next_issue_date_after(last_d, cadence, end_date=end_d)
                else:
                    nxt = next_issue_date_on_or_after(anchor, cadence, end_date=end_d)
            else:
                nxt = next_issue_date_on_or_after(anchor, cadence, end_date=end_d)

        if resuming:
            if nxt is None:
                raise HTTPException(
                    status_code=409,
                    detail="Schedule has no remaining issue dates before end_date; extend end_date to resume.",
                )
            updates["status"] = "active"
            updates["consecutive_failures"] = 0
            updates["last_error"] = None
            updates["waiting_since"] = None
            updates["waiting_reason"] = None

        updates["next_issue_date"] = nxt.isoformat() if nxt else None
        updates["next_due_at"] = (
            compute_next_due_at(nxt, row["init_time"], row["init_source"]).isoformat()
            if nxt
            else None
        )

    if updates:
        updates["updated_at"] = clock.isoformat()
        async with get_db() as conn:
            await conn.execute(
                sa.update(forecast_schedules)
                .where(forecast_schedules.c.id == schedule_id)
                .values(**updates)
            )
            refreshed = (
                (
                    await conn.execute(
                        sa.select(forecast_schedules).where(forecast_schedules.c.id == schedule_id)
                    )
                )
                .mappings()
                .fetchone()
            )
        row = dict(refreshed)
    return _row_to_out(row)


async def delete_schedule(schedule_id: str, user: AuthenticatedUser) -> None:
    await _get_owned_schedule(schedule_id, user)
    async with get_db() as conn:
        await conn.execute(
            sa.delete(forecast_schedules).where(forecast_schedules.c.id == schedule_id)
        )


async def run_schedule_now(
    schedule_id: str,
    user: AuthenticatedUser,
    *,
    force: bool = False,
    probe: InitDataProbe | None = None,
    now: datetime | None = None,
) -> RunNowOut:
    clock = now or _now_utc()
    row = await _get_owned_schedule(schedule_id, user)

    if row.get("active_job_id"):
        active_id = str(row["active_job_id"])
        if active_id.startswith(_CLAIM_PREFIX):
            if _is_stale_claim(row.get("updated_at"), clock.isoformat()):
                await _release_schedule_claim(schedule_id, active_id, clock.isoformat())
            else:
                raise HTTPException(
                    status_code=409,
                    detail="A forecast job for this schedule is already in progress.",
                )
        else:
            async with get_db() as conn:
                active_status = (
                    await conn.execute(sa.select(jobs.c.status).where(jobs.c.id == active_id))
                ).scalar()
            if active_status in ACTIVE_STATUSES:
                raise HTTPException(
                    status_code=409,
                    detail="A forecast job for this schedule is already in progress.",
                )
            # Active job finished before reconciliation ran; clear so claim can proceed.
            async with get_db() as conn:
                await conn.execute(
                    sa.update(forecast_schedules)
                    .where(
                        forecast_schedules.c.id == schedule_id,
                        forecast_schedules.c.active_job_id == active_id,
                    )
                    .values(active_job_id=None, updated_at=clock.isoformat())
                )

    start_d = date.fromisoformat(row["start_date"])
    end_d = date.fromisoformat(row["end_date"]) if row.get("end_date") else None
    today = clock.date()
    if today < start_d and not force:
        raise HTTPException(
            status_code=409,
            detail=f"Schedule does not start until {start_d.isoformat()}.",
        )
    target_date = min(today, end_d) if end_d is not None else today

    active_probe = probe or InitDataProbe()
    if not force:
        result = await active_probe.check(row["init_source"], target_date, row["init_time"])
        if not result.available:
            async with get_db() as conn:
                await conn.execute(
                    sa.update(forecast_schedules)
                    .where(forecast_schedules.c.id == schedule_id)
                    .values(last_checked_at=clock.isoformat(), updated_at=clock.isoformat())
                )
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{row['init_source'].upper()} {target_date.isoformat()} {row['init_time']}Z "
                    "initialization data is not yet available upstream."
                ),
            )

    now_iso = clock.isoformat()
    claim_token = await _claim_schedule_for_submission(schedule_id, now_iso)
    if claim_token is None:
        raise HTTPException(
            status_code=409,
            detail="A forecast job for this schedule is already in progress.",
        )
    try:
        forecast = await _submit_for_schedule(row, target_issue_date=target_date)
    except Exception:
        await _release_schedule_claim(schedule_id, claim_token, now_iso)
        raise

    cadence = _cadence_from_row(row)
    next_issue = next_issue_date_after(target_date, cadence, end_date=end_d)
    next_due = (
        compute_next_due_at(next_issue, row["init_time"], row["init_source"]).isoformat()
        if next_issue
        else None
    )
    async with get_db() as conn:
        await conn.execute(
            sa.update(forecast_schedules)
            .where(
                forecast_schedules.c.id == schedule_id,
                forecast_schedules.c.active_job_id == claim_token,
            )
            .values(
                active_job_id=forecast.id,
                last_job_id=forecast.id,
                last_run_issue_date=target_date.isoformat(),
                last_checked_at=now_iso,
                waiting_since=None,
                waiting_reason=None,
                last_error=None,
                next_issue_date=next_issue.isoformat() if next_issue else None,
                next_due_at=next_due,
                updated_at=now_iso,
            )
        )
        updated = (
            (
                await conn.execute(
                    sa.select(forecast_schedules).where(forecast_schedules.c.id == schedule_id)
                )
            )
            .mappings()
            .fetchone()
        )
    return RunNowOut(schedule=_row_to_out(dict(updated)), forecast=forecast)


# ---------------------------------------------------------------------------
# Scheduler tick
# ---------------------------------------------------------------------------


async def _reconcile_active_jobs(now_iso: str, summary: SchedulerTickOut) -> None:
    async with get_db() as conn:
        rows = [
            dict(r)
            for r in (
                await conn.execute(
                    sa.select(forecast_schedules).where(
                        forecast_schedules.c.active_job_id.is_not(None)
                    )
                )
            )
            .mappings()
            .fetchall()
        ]

    for row in rows:
        job_id = str(row["active_job_id"])
        if job_id.startswith(_CLAIM_PREFIX):
            # Another process is mid-submission; only clear if the claim went stale.
            if _is_stale_claim(row.get("updated_at"), now_iso):
                await _release_schedule_claim(row["id"], job_id, now_iso)
            continue
        async with get_db() as conn:
            job_row = (
                (
                    await conn.execute(
                        sa.select(jobs.c.status, jobs.c.error).where(jobs.c.id == job_id)
                    )
                )
                .mappings()
                .fetchone()
            )
        job_status = job_row["status"] if job_row else "failed"
        if job_status in ACTIVE_STATUSES:
            continue

        if job_status == "complete":
            new_status = "completed" if row.get("next_issue_date") is None else row["status"]
            if new_status == "completed" and row["status"] != "completed":
                summary.completed += 1
            updates = {
                "active_job_id": None,
                "consecutive_failures": 0,
                "last_error": None,
                "status": new_status,
                "updated_at": now_iso,
            }
        else:
            failures = (row.get("consecutive_failures") or 0) + 1
            detail = (
                job_row["error"]
                if job_row and job_row.get("error")
                else f"Forecast job {job_id} ended with status {job_status}."
            )
            new_status = row["status"]
            if failures >= MAX_CONSECUTIVE_FAILURES:
                new_status = "paused"
                detail = f"Auto-paused after {failures} consecutive failures. Last error: {detail}"
                summary.paused += 1
            updates = {
                "active_job_id": None,
                "consecutive_failures": failures,
                "last_error": detail,
                "status": new_status,
                "updated_at": now_iso,
            }

        async with get_db() as conn:
            await conn.execute(
                sa.update(forecast_schedules)
                .where(forecast_schedules.c.id == row["id"])
                .values(**updates)
            )


async def _process_due_schedule(
    row: dict,
    *,
    clock: datetime,
    probe: InitDataProbe,
    probe_cache: dict[ProbeCacheKey, ProbeResult],
    summary: SchedulerTickOut,
) -> None:
    now_iso = clock.isoformat()
    cadence = _cadence_from_row(row)
    next_issue = date.fromisoformat(row["next_issue_date"])
    end_d = date.fromisoformat(row["end_date"]) if row.get("end_date") else None

    catchup = resolve_catchup_target(
        next_issue,
        cadence,
        init_time=row["init_time"],
        init_source=row["init_source"],
        now=clock,
        end_date=end_d,
    )
    if catchup is None:
        return

    target_date = catchup.target_date
    result = await probe.check(row["init_source"], target_date, row["init_time"], cache=probe_cache)
    if result.available:
        claim_token = await _claim_schedule_for_submission(row["id"], now_iso, require_active=True)
        if claim_token is None:
            return
        try:
            forecast = await _submit_for_schedule(row, target_issue_date=target_date)
        except Exception as exc:  # noqa: BLE001
            summary.errors += 1
            failures = (row.get("consecutive_failures") or 0) + 1
            new_status = "paused" if failures >= MAX_CONSECUTIVE_FAILURES else row["status"]
            if new_status == "paused" and row["status"] != "paused":
                summary.paused += 1
            err_detail = str(getattr(exc, "detail", exc))
            if new_status == "paused":
                err_detail = (
                    f"Auto-paused after {failures} consecutive failures. Last error: {err_detail}"
                )
            async with get_db() as conn:
                await conn.execute(
                    sa.update(forecast_schedules)
                    .where(
                        forecast_schedules.c.id == row["id"],
                        forecast_schedules.c.active_job_id == claim_token,
                    )
                    .values(
                        active_job_id=None,
                        consecutive_failures=failures,
                        last_error=err_detail,
                        status=new_status,
                        last_checked_at=now_iso,
                        updated_at=now_iso,
                    )
                )
            return

        following = next_issue_date_after(target_date, cadence, end_date=end_d)
        next_due = (
            compute_next_due_at(following, row["init_time"], row["init_source"]).isoformat()
            if following
            else None
        )
        async with get_db() as conn:
            await conn.execute(
                sa.update(forecast_schedules)
                .where(
                    forecast_schedules.c.id == row["id"],
                    forecast_schedules.c.active_job_id == claim_token,
                )
                .values(
                    active_job_id=forecast.id,
                    last_job_id=forecast.id,
                    last_run_issue_date=target_date.isoformat(),
                    last_checked_at=now_iso,
                    waiting_since=None,
                    waiting_reason=None,
                    last_error=None,
                    next_issue_date=following.isoformat() if following else None,
                    next_due_at=next_due,
                    updated_at=now_iso,
                )
            )
        summary.triggered += 1
        return

    if is_missing_data_stale(
        target_date,
        cadence,
        init_time=row["init_time"],
        init_source=row["init_source"],
        now=clock,
        end_date=end_d,
    ):
        following = next_issue_date_after(target_date, cadence, end_date=end_d)
        next_due = (
            compute_next_due_at(following, row["init_time"], row["init_source"]).isoformat()
            if following
            else None
        )
        new_status = "completed" if following is None else row["status"]
        if new_status == "completed" and row["status"] != "completed":
            summary.completed += 1
        missed_msg = (
            f"Skipped {target_date.isoformat()}: {row['init_source'].upper()} {row['init_time']}Z "
            f"initialization data was unavailable after {MISSING_DATA_TIMEOUT_HOURS}h."
        )
        async with get_db() as conn:
            await conn.execute(
                sa.update(forecast_schedules)
                .where(forecast_schedules.c.id == row["id"])
                .values(
                    last_checked_at=now_iso,
                    waiting_since=None,
                    waiting_reason=None,
                    last_error=missed_msg,
                    next_issue_date=following.isoformat() if following else None,
                    next_due_at=next_due,
                    status=new_status,
                    updated_at=now_iso,
                )
            )
        return

    waiting_reason = (
        f"Waiting for {row['init_source'].upper()} {target_date.isoformat()} {row['init_time']}Z "
        f"initialization data (last checked {clock.strftime('%H:%M')} UTC)"
    )
    async with get_db() as conn:
        await conn.execute(
            sa.update(forecast_schedules)
            .where(forecast_schedules.c.id == row["id"])
            .values(
                last_checked_at=now_iso,
                waiting_since=row.get("waiting_since") or now_iso,
                waiting_reason=waiting_reason,
                updated_at=now_iso,
            )
        )
    summary.waiting += 1


async def run_scheduler_tick(
    *,
    probe: InitDataProbe | None = None,
    now: datetime | None = None,
) -> SchedulerTickOut:
    """Reconcile in-flight scheduled jobs and trigger any due schedules whose init data is ready."""
    async with _TICK_LOCK:
        clock = now or _now_utc()
        if clock.tzinfo is None:
            clock = clock.replace(tzinfo=UTC)
        now_iso = clock.isoformat()
        summary = SchedulerTickOut()

        await _reconcile_active_jobs(now_iso, summary)

        async with get_db() as conn:
            due_rows = [
                dict(r)
                for r in (
                    await conn.execute(
                        sa.select(forecast_schedules).where(
                            forecast_schedules.c.status == "active",
                            forecast_schedules.c.active_job_id.is_(None),
                            forecast_schedules.c.next_issue_date.is_not(None),
                            forecast_schedules.c.next_due_at.is_not(None),
                            forecast_schedules.c.next_due_at <= now_iso,
                        )
                    )
                )
                .mappings()
                .fetchall()
            ]

        active_probe = probe or InitDataProbe()
        probe_cache: dict[ProbeCacheKey, ProbeResult] = {}
        for row in due_rows:
            summary.checked += 1
            await _process_due_schedule(
                row,
                clock=clock,
                probe=active_probe,
                probe_cache=probe_cache,
                summary=summary,
            )
        return summary
