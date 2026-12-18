"""Forecast schedule CRUD, preview, manual trigger, and scheduler tick (Imperative Shell).

Every scheduled run goes through one fire path (``_fire``): claim the schedule's
lease, submit the issue date's forecast, record it and advance to the next slot.
A schedule whose first slot is ready fires as it is created. A finished run is
settled (``_settle``) whenever schedules are read and before the schedule fires
again, so neither waits on a scheduler tick.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

import httpx
import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, ValidationError

from ai_almanac.server.auth import AuthenticatedUser
from ai_almanac.server.db import get_db
from ai_almanac.server.services import job_access, job_submission, ledger, workspaces
from ai_almanac.server.services.forecast_models import parse_init_source
from ai_almanac.server.services.forecast_pipeline import INIT_DATA_FEEDS, ArchiveLayout
from ai_almanac.server.services.job_manager import ACTIVE_STATUSES
from ai_almanac.server.services.job_submission import (
    ForecastBasis,
    ForecastCreate,
    ForecastExtent,
    ForecastOut,
    ForecastParams,
    forecast_row_to_out,
)
from ai_almanac.server.services.schedule_domain import (
    MAX_CONSECUTIVE_FAILURES,
    MISSING_DATA_TIMEOUT_HOURS,
    CadenceKind,
    CadenceSpec,
    LeadDay,
    ResourceEstimate,
    ScheduleStatus,
    ScheduleValidationError,
    Weekday,
    describe_cadence,
    due_at,
    estimate_schedule_resources,
    first_issue_date,
    following_issue_date,
    is_missing_data_stale,
    resolve_catchup_target,
    validate_cadence_and_lead_day,
)
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.tables import forecast_schedules, jobs
from ai_almanac.settings import get_packaged_forecast_models, settings

logger = logging.getLogger(__name__)

# Serializes ticks within a process; the claim lease guards across processes.
_TICK_LOCK = asyncio.Lock()
CLAIM_LEASE = timedelta(minutes=10)
PROBE_TIMEOUT_SECONDS = 10.0
_NAME_LIMIT = 160
_DAY = timedelta(days=1)
_IN_PROGRESS = "A forecast for this schedule is already in progress."

TickOutcome = Literal[
    "not_due", "busy", "triggered", "waiting", "skipped", "completed", "paused", "error", "settled"
]


# ---------------------------------------------------------------------------
# API schemas
# ---------------------------------------------------------------------------

InitSource = Annotated[str, AfterValidator(parse_init_source)]


def _distinct(models: list[str]) -> list[str]:
    if len(set(models)) != len(models):
        raise ValueError("models lists the same model twice")
    return models


ScheduleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


# A season starting in the last supported year may finish in the following year.
ScheduleDate = Annotated[date, Field(ge=date(1900, 1, 1), le=date(2201, 12, 31))]


class SchedulePreviewRequest(BaseModel):
    source_forecast_id: str | None = None
    blend_id: str | None = None
    models: list[str] | None = None
    forecast_model_ids: list[str] | None = None
    init_source: InitSource | None = None
    cadence_kind: CadenceKind | None = None
    cadence_weekdays: list[Weekday] | None = None
    lead_day: LeadDay | None = None
    season: SeasonWindow | None = None
    season_year: int | None = Field(default=None, ge=1900, le=2200)
    start_date: ScheduleDate | None = None
    end_date: ScheduleDate | None = None
    params: ForecastParams | None = None


class ScheduleCreateRequest(SchedulePreviewRequest):
    name: ScheduleName | None = None
    workspace_id: str | None = None


class ScheduleUpdateRequest(BaseModel):
    name: ScheduleName | None = None
    status: Literal["active", "paused"] | None = None
    cadence_kind: CadenceKind | None = None
    cadence_weekdays: list[Weekday] | None = None
    lead_day: LeadDay | None = None
    end_date: ScheduleDate | None = Field(
        default=None,
        description="Last issue date. An explicit null removes it (standalone schedules only).",
    )
    models: Annotated[list[str], Field(min_length=1), AfterValidator(_distinct)] | None = Field(
        default=None, description="Models a standalone schedule runs from its next run on."
    )
    init_source: InitSource | None = None
    extent: ForecastExtent | None = Field(
        default=None, description="Area a standalone schedule covers from its next run on."
    )


class ScheduleCadenceOut(BaseModel):
    cadence_kind: CadenceKind
    cadence_weekdays: list[int]
    cadence_description: str
    lead_day: int
    init_source: str
    start_date: str
    end_date: str | None = None


class SchedulePreviewOut(ScheduleCadenceOut):
    is_blend: bool
    first_issue_date: str | None = None
    first_due_at: str | None = None
    starts_immediately: bool = False
    resource_estimate: ResourceEstimate


class ScheduleOut(ScheduleCadenceOut):
    id: str
    user_id: str
    workspace_id: str | None = None
    name: str
    status: ScheduleStatus
    source_forecast_id: str | None = None
    blend_id: str | None = None
    model_source_ids: list[str] | None = None
    season_window: SeasonWindow | None = None
    season_year: int | None = None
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
    recent_runs: list[ForecastOut] = []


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


class _ScheduleBusy(Exception):
    """Another fire holds the schedule's lease, or a run is already in flight."""


# ---------------------------------------------------------------------------
# Rows and mapping
# ---------------------------------------------------------------------------


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _optional_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _end_date(row: dict) -> date | None:
    return _optional_date(row["end_date"])


def _cadence_from_row(row: dict) -> CadenceSpec:
    return CadenceSpec(
        kind=row["cadence_kind"],
        weekdays=tuple(row["cadence_weekdays"] or ()),
        month_days=tuple(row["params_json"].get("cadence_month_days") or ()),
    )


def _cadence_fields(cadence: CadenceSpec, lead_day: int) -> dict:
    return {
        "cadence_kind": cadence.kind,
        "cadence_weekdays": list(cadence.weekdays),
        "cadence_description": describe_cadence(cadence, lead_day),
        "lead_day": lead_day,
    }


def _schedule_fields(row: dict) -> dict:
    return {
        **row,
        **_cadence_fields(_cadence_from_row(row), row["lead_day"]),
        "season_window": row["season_window_json"],
        "params": row["params_json"],
    }


def _schedule_out(row: dict, resource_estimate: ResourceEstimate | None = None) -> ScheduleOut:
    return ScheduleOut.model_validate(
        {**_schedule_fields(row), "resource_estimate": resource_estimate}
    )


def _next_values(issue_date: date | None, init_source: str) -> dict:
    """The next slot's columns: the issue date and when its init data is due."""
    return {
        "next_issue_date": issue_date.isoformat() if issue_date else None,
        "next_due_at": due_at(issue_date, init_source).isoformat() if issue_date else None,
    }


def _advance(row: dict, after: date) -> dict:
    """The next slot after ``after`` within the schedule's end date."""
    following = following_issue_date(after, _cadence_from_row(row), _end_date(row))
    return _next_values(following, row["init_source"])


def _failure_values(row: dict, detail: str) -> dict:
    """Count one more failure, pausing the schedule once failures keep repeating."""
    failures = row["consecutive_failures"] + 1
    if failures < MAX_CONSECUTIVE_FAILURES:
        return {"consecutive_failures": failures, "last_error": detail}
    return {
        "consecutive_failures": failures,
        "status": "paused",
        "last_error": f"Auto-paused after {failures} consecutive failures. Last error: {detail}",
    }


def _failed_run_detail(job: dict | None) -> str:
    if job is None:
        return "The forecast run could not be found."
    return job["error"] or f"The forecast ended with status {job['status']}."


def _settled_values(row: dict, job: dict | None) -> dict:
    """Release a finished run; a schedule with no slots left is completed
    (with the failure kept in last_error) unless failures paused it."""
    succeeded = job is not None and job["status"] == "complete"
    values = (
        {"consecutive_failures": 0, "last_error": None}
        if succeeded
        else _failure_values(row, _failed_run_detail(job))
    )
    if row["next_issue_date"] is None and "status" not in values:
        values["status"] = "completed"
    return {"active_job_id": None, **values}


def _status_change(row: dict, values: dict) -> TickOutcome | None:
    new_status = values.get("status")
    if new_status in ("completed", "paused") and new_status != row["status"]:
        return new_status
    return None


async def _load_row(schedule_id: str) -> dict:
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
    if row is None:
        raise HTTPException(status_code=404, detail=f"Unknown forecast schedule: {schedule_id!r}")
    return dict(row)


async def _get_owned_schedule(schedule_id: str, user: AuthenticatedUser) -> dict:
    row = await _load_row(schedule_id)
    if row["user_id"] != user.id:
        raise HTTPException(status_code=404, detail=f"Unknown forecast schedule: {schedule_id!r}")
    return row


async def _update(schedule_id: str, values: dict, *conditions: sa.ColumnElement[bool]) -> bool:
    """Write ``values`` to the schedule when ``conditions`` hold; whether it did."""
    async with get_db() as conn:
        result = await conn.execute(
            sa.update(forecast_schedules)
            .where(forecast_schedules.c.id == schedule_id, *conditions)
            .values(**values)
        )
    return result.rowcount == 1


def _still_targets(row: dict) -> sa.ColumnElement[bool]:
    """The schedule still waits on the slot read in ``row`` (no edit moved it since)."""
    return forecast_schedules.c.next_issue_date.is_not_distinct_from(row["next_issue_date"])


# ---------------------------------------------------------------------------
# Resolving a schedule request
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ScheduleSpec:
    """A schedule request resolved against its forecast basis."""

    name: str
    request: ForecastCreate
    cadence: CadenceSpec
    lead_day: int
    start_date: date
    end_date: date | None
    season_year: int | None
    season_window: SeasonWindow | None
    last_run_issue_date: date | None
    first_issue_date: date | None
    resource_estimate: ResourceEstimate

    @property
    def init_source(self) -> str:
        return self.request.params.init_source

    def stored_values(self) -> dict:
        """The schedule columns this spec sets; unset ones keep their defaults."""
        params = self.request.params.model_dump(mode="json", exclude={"init_time", "init_source"})
        if self.request.forecast_model_ids is not None:
            params["forecast_model_ids"] = self.request.forecast_model_ids
        if self.cadence.month_days:
            params["cadence_month_days"] = list(self.cadence.month_days)
        values = {
            "blend_id": self.request.blend_id,
            "model_source_ids": self.request.models,
            "init_source": self.init_source,
            "cadence_kind": self.cadence.kind,
            "cadence_weekdays": list(self.cadence.weekdays),
            "lead_day": self.lead_day,
            "season_window_json": self.season_window.model_dump() if self.season_window else None,
            "season_year": self.season_year,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "params_json": params,
            "last_run_issue_date": (
                self.last_run_issue_date.isoformat() if self.last_run_issue_date else None
            ),
            **_next_values(self.first_issue_date, self.init_source),
        }
        return {key: value for key, value in values.items() if value is not None}


def _unprocessable(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def _last_planned_issue_date(cfg: dict) -> date | None:
    plan = cfg.get("season_plan") or {}
    planned = [
        date.fromisoformat(raw)
        for run in plan.get("runs") or []
        for raw in run.get("issue_dates") or []
    ]
    return max(planned, default=None)


async def _with_source_forecast(
    body: SchedulePreviewRequest, user_id: str
) -> tuple[SchedulePreviewRequest, date | None]:
    """The request filled in from the forecast it continues, and that forecast's
    last issue date. Fields the request sets win; naming a blend or models
    replaces the source's basis."""
    if body.source_forecast_id is None:
        return body, None
    row = await job_submission.readable_forecast(body.source_forecast_id, user_id)
    cfg = json.loads(row["config_json"] or "{}")
    saved = job_submission.saved_forecast_request(cfg, None)
    keeps_basis = body.blend_id is None and body.models is None
    merged = body.model_copy(
        update={
            "blend_id": saved.blend_id if keeps_basis else body.blend_id,
            "models": saved.models if keeps_basis else body.models,
            "forecast_model_ids": body.forecast_model_ids
            or (saved.forecast_model_ids if keeps_basis else None),
            "params": body.params or saved.params,
            "season": body.season or saved.season,
            "season_year": body.season_year or saved.season_year,
        }
    )
    return merged, _last_planned_issue_date(cfg)


def _forecast_request(body: SchedulePreviewRequest) -> ForecastCreate:
    """The forecast each run submits. Runs start from the issue date's 00Z
    analysis, so a saved init time is dropped."""
    params = (body.params or ForecastParams()).model_copy(
        update={
            "init_time": None,
            **({"init_source": body.init_source} if body.init_source else {}),
        }
    )
    is_blend = body.blend_id is not None
    try:
        return ForecastCreate(
            blend_id=body.blend_id,
            models=None if is_blend else body.models,
            forecast_model_ids=body.forecast_model_ids if is_blend else None,
            params=params,
            season_year=body.season_year,
            season=body.season,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"]) from exc


def _blend_archive_cadence(basis: ForecastBasis) -> CadenceSpec:
    """The calendar the blend's season plan issues on: the union of the members'
    month-day schedules, else of their weekdays (see forecast_pipeline.plan_season)."""
    layouts = [
        ArchiveLayout.parse((basis.sources_by_name.get(name) or {}).get("metadata") or {})
        for name in basis.forecast_model_ids
    ]
    return CadenceSpec(
        kind="blend",
        weekdays=tuple(sorted({day for layout in layouts for day in layout.init_weekdays})),
        month_days=tuple(sorted({entry for layout in layouts for entry in layout.init_month_days})),
    )


def _model_ensembles(basis: ForecastBasis) -> list[bool]:
    registry = get_packaged_forecast_models()
    return [
        job_submission.member_forecast_model(
            name, basis.sources_by_name.get(name) or {}, registry
        ).ensemble
        is not None
        for name in basis.forecast_model_ids
    ]


def _default_name(basis: ForecastBasis, season_year: int, *, is_blend: bool) -> str:
    if is_blend:
        snapshot = basis.blend_fields.get("blend_config_snapshot") or {}
        subject = snapshot.get("name") or "Blend"
    else:
        subject = ", ".join(
            (basis.sources_by_name.get(key) or {}).get("name") or key for key in basis.model_names
        )
    return f"{basis.window.label(season_year)} — {subject}"


def _check_season_dates(window: SeasonWindow, year: int, start: date, end: date | None) -> None:
    first, last = window.issue_dates_in(year)
    if not first <= start <= last or (end is not None and not first <= end <= last):
        raise ScheduleValidationError(
            f"Choose dates within {window.label(year)} ({first} to {last}), "
            "or change the season year."
        )


def _schedule_window(
    body: SchedulePreviewRequest,
    basis: ForecastBasis,
    season_year: int,
    *,
    is_blend: bool,
    today: date,
) -> tuple[date, date | None]:
    """Bound seasonal schedules to the selected occurrence, allowing a shorter interval."""
    season_start, season_end = basis.window.issue_dates_in(season_year)
    if is_blend or body.season is not None:
        start = body.start_date or season_start
        end = body.end_date or (season_end if is_blend else None)
        if is_blend and end is not None and start.year == end.year == season_year:
            snapshot = basis.blend_fields["blend_config_snapshot"]
            if (snapshot.get("blend_params") or {}).get("fixed_cutoff_month_day"):
                # Workspace dates can extend past the blend's trained window within this year.
                start, end = max(start, season_start), min(end, season_end)
        _check_season_dates(basis.window, season_year, start, end)
    else:
        start, end = body.start_date or today, body.end_date
        if body.season_year is not None and start.year != season_year:
            raise ScheduleValidationError(f"Choose a start date in {season_year}.")
    if (end is not None and end < today) or (
        body.season is not None and end is None and season_end < today
    ):
        raise ScheduleValidationError(
            "This schedule has already ended. Choose a later season or use Run once "
            "for a past forecast."
        )
    if end is not None and end < start:
        raise ScheduleValidationError(
            f"end_date ({end.isoformat()}) cannot be before start_date ({start.isoformat()})."
        )
    return start, end


def _plan_schedule(
    body: SchedulePreviewRequest,
    request: ForecastCreate,
    basis: ForecastBasis,
    *,
    last_run: date | None,
    now: datetime,
) -> _ScheduleSpec:
    today = now.date()
    is_blend = request.blend_id is not None
    season_year = request.season_year or basis.window.start_year_on(body.start_date or today)
    if not 1900 <= season_year <= 2200:
        raise ScheduleValidationError("Choose a season year from 1900 to 2200.")
    start, end = _schedule_window(body, basis, season_year, is_blend=is_blend, today=today)
    cadence, lead_day = validate_cadence_and_lead_day(
        cadence_kind=body.cadence_kind,
        cadence_weekdays=body.cadence_weekdays,
        lead_day=body.lead_day,
        blend_cadence=_blend_archive_cadence(basis) if is_blend else None,
        default_weekday=start.weekday(),
    )
    first = first_issue_date(max(start, last_run + _DAY) if last_run else start, cadence, end)
    if first:
        first = (
            resolve_catchup_target(
                first, cadence, init_source=request.params.init_source, now=now, end_date=end
            )
            or first
        )
    keeps_season = is_blend or request.season is not None
    return _ScheduleSpec(
        name=_default_name(basis, season_year, is_blend=is_blend),
        request=request,
        cadence=cadence,
        lead_day=lead_day,
        start_date=start,
        end_date=end,
        season_year=season_year if keeps_season else request.season_year,
        season_window=basis.window if keeps_season else None,
        last_run_issue_date=last_run,
        first_issue_date=first,
        resource_estimate=estimate_schedule_resources(
            model_ensembles=_model_ensembles(basis),
            lead_day=lead_day,
            cadence=cadence,
            start_date=start,
            end_date=end,
            today=first or (end or today) + _DAY,
        ),
    )


async def _runnable_basis(request: ForecastCreate, user_id: str) -> ForecastBasis:
    """The request's forecast basis; refused when its models can't run live or
    can't start from its initialization data source."""
    basis = await job_submission.resolve_forecast_basis(request, user_id)
    if blockers := basis.blockers():
        raise HTTPException(
            status_code=400,
            detail=f"{basis.subject} cannot run as a live forecast. " + " ".join(blockers),
        )
    job_submission.refuse_init_source_the_models_cant_use(
        basis, request.params.init_source, get_packaged_forecast_models()
    )
    return basis


async def _resolve_spec(
    body: SchedulePreviewRequest, user_id: str, *, now: datetime
) -> _ScheduleSpec:
    body, last_run = await _with_source_forecast(body, user_id)
    request = _forecast_request(body)
    basis = await _runnable_basis(request, user_id)
    try:
        return _plan_schedule(body, request, basis, last_run=last_run, now=now)
    except ScheduleValidationError as exc:
        raise _unprocessable(exc) from exc


# ---------------------------------------------------------------------------
# Editing a schedule
# ---------------------------------------------------------------------------


def _edited_end_date(body: ScheduleUpdateRequest, row: dict) -> date | None:
    if "end_date" not in body.model_fields_set:
        return _end_date(row)
    if body.end_date is None and row["blend_id"]:
        raise ScheduleValidationError("Blend-backed schedules need the season's end date.")
    if body.end_date is not None and body.end_date < date.fromisoformat(row["start_date"]):
        raise ScheduleValidationError("end_date cannot be before start_date.")
    if body.end_date and row["season_window_json"]:
        window = SeasonWindow.model_validate(row["season_window_json"])
        start = date.fromisoformat(row["start_date"])
        year = row["season_year"] or window.start_year_on(start)
        _check_season_dates(window, year, start, body.end_date)
    return body.end_date


def _rescheduled_issue_date(
    row: dict, cadence: CadenceSpec, end: date | None, today: date, *, resuming: bool
) -> date | None:
    """The next slot after an edit. Resuming looks forward from today; other edits
    keep a slot still pending from the past. Never at or before the last run."""
    pending = _optional_date(row["next_issue_date"]) or today
    anchor = max(date.fromisoformat(row["start_date"]), today if resuming else min(pending, today))
    if last_run := _optional_date(row["last_run_issue_date"]):
        anchor = max(anchor, last_run + _DAY)
    return first_issue_date(anchor, cadence, end)


def _edited_values(row: dict, body: ScheduleUpdateRequest, today: date) -> dict:
    """The columns a PATCH changes, with the next slot recomputed when the
    calendar changes or the schedule resumes."""
    stored = _cadence_from_row(row)
    cadence, lead_day = validate_cadence_and_lead_day(
        cadence_kind=body.cadence_kind or stored.kind,
        cadence_weekdays=(
            body.cadence_weekdays
            if body.cadence_weekdays is not None
            else list(stored.weekdays) or None
        ),
        lead_day=body.lead_day if body.lead_day is not None else row["lead_day"],
        blend_cadence=stored if row["blend_id"] else None,
        default_weekday=date.fromisoformat(row["start_date"]).weekday(),
    )
    end = _edited_end_date(body, row)
    values: dict = {}
    if body.name is not None:
        values["name"] = body.name[:_NAME_LIMIT]
    if lead_day != row["lead_day"]:
        values["lead_day"] = lead_day
    rescheduled = cadence != stored or end != _end_date(row)
    if rescheduled:
        values |= {
            "cadence_kind": cadence.kind,
            "cadence_weekdays": list(cadence.weekdays),
            "end_date": end.isoformat() if end else None,
        }
    if body.status == "paused":
        values |= {"status": "paused", "waiting_since": None, "waiting_reason": None}
    resuming = body.status == "active" and row["status"] != "active"
    if resuming:
        values |= {
            "status": "active",
            "consecutive_failures": 0,
            "last_error": None,
            "waiting_since": None,
            "waiting_reason": None,
        }
    forecast = _edited_forecast_values(row, body)
    init_source = forecast.get("init_source", row["init_source"])
    if resuming or rescheduled:
        next_issue = _rescheduled_issue_date(row, cadence, end, today, resuming=resuming)
        values |= _next_values(next_issue, init_source)
    elif "init_source" in forecast:
        values |= _next_values(_optional_date(row["next_issue_date"]), init_source)
    if "init_source" in forecast:
        values |= {"waiting_since": None, "waiting_reason": None}
    return values | forecast


# The columns an edit to what later runs forecast writes.
_FORECAST_COLUMNS = frozenset({"model_source_ids", "init_source", "params_json"})


def _edited_forecast_values(row: dict, body: ScheduleUpdateRequest) -> dict:
    """The columns that change what each later run forecasts. A blend schedule
    runs its blend's models over the blend's area, so only its source changes."""
    if row["blend_id"] and (body.models is not None or body.extent is not None):
        raise ScheduleValidationError(
            "A blend schedule runs the blend's models over the blend's area; "
            "only its initialization data source can change."
        )
    if not row["blend_id"] and "extent" in body.model_fields_set and body.extent is None:
        raise ScheduleValidationError("Choose your study area or Global for this schedule.")
    values: dict = {}
    if body.models is not None:
        values["model_source_ids"] = body.models
    if body.init_source is not None:
        values["init_source"] = body.init_source
    if body.extent is not None:
        extent = body.model_dump(mode="json", include={"extent"})["extent"]
        values["params_json"] = {**row["params_json"], "extent": extent}
    return values


# ---------------------------------------------------------------------------
# Firing and settling runs
# ---------------------------------------------------------------------------


async def init_data_available(
    init_source: str, issue_date: date, *, client: httpx.AsyncClient | None = None
) -> bool:
    """Whether the init source has published the issue date's 00Z analysis (one HTTP HEAD)."""
    url = INIT_DATA_FEEDS[init_source].url_template.format(ymd=issue_date.strftime("%Y%m%d"))
    try:
        if client is not None:
            response = await client.head(url, timeout=PROBE_TIMEOUT_SECONDS)
        else:
            async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_SECONDS) as owned:
                response = await owned.head(url)
    except httpx.HTTPError as exc:
        logger.warning("Init data check failed for %s: %s", url, exc)
        return False
    return response.is_success


def _forecast_request_from_row(row: dict) -> ForecastCreate:
    is_blend = row["blend_id"] is not None
    params = row["params_json"]
    return ForecastCreate.model_validate(
        {
            "blend_id": row["blend_id"],
            "models": None if is_blend else row["model_source_ids"],
            "forecast_model_ids": params.get("forecast_model_ids") if is_blend else None,
            "params": ForecastParams.model_validate({**params, "init_source": row["init_source"]}),
            "season_year": row["season_year"],
            "season": row["season_window_json"],
        },
        context=job_submission.STORED_REQUEST,
    )


async def _submit_for_schedule(
    row: dict, target: date, attribution: ledger.Attribution | None = None
) -> ForecastOut:
    """Submit the target issue date's forecast: a blend replays its season to
    date, a standalone schedule rolls out just that date."""
    try:
        job = await job_submission.build_forecast_job(
            _forecast_request_from_row(row),
            row["user_id"],
            today=target,
            lead_day=row["lead_day"],
            issue_dates_override=None if row["blend_id"] else (target,),
            schedule_id=row["id"],
        )
    except HTTPException as exc:
        # Schedules created before models listed their init sources can't
        # switch source, so the owner is told to re-create it.
        refusal = job_submission.init_source_refusal(
            exc, "This schedule can't run:", "Create a new schedule that starts from {allowed}."
        )
        if refusal is None:
            raise
        raise refusal from exc
    forecast = await job_submission.submit_forecast_job(
        job,
        row["user_id"],
        attribution=attribution or ledger.Attribution.by_user(row["user_id"]),
    )
    if row["workspace_id"]:
        await _attach_to_workspace(row["workspace_id"], forecast.id)
    return forecast


async def _attach_to_workspace(workspace_id: str, job_id: str) -> None:
    try:
        await workspaces.link_job(workspace_id, job_id)
    except workspaces.WorkspaceError as exc:
        logger.warning("Could not attach scheduled forecast to workspace %s: %s", workspace_id, exc)


async def _claim(schedule_id: str, now: datetime, *, only_active: bool) -> bool:
    """Take the schedule's submission lease; False while a run is in flight or
    another fire holds a fresh lease."""
    stale = (now - CLAIM_LEASE).isoformat()
    conditions = [
        forecast_schedules.c.active_job_id.is_(None),
        sa.or_(forecast_schedules.c.claimed_at.is_(None), forecast_schedules.c.claimed_at < stale),
    ]
    if only_active:
        conditions.append(forecast_schedules.c.status == "active")
    return await _update(schedule_id, {"claimed_at": now.isoformat()}, *conditions)


async def _record_fired(row: dict, target: date, job_id: str, stamp: str) -> None:
    """Record the submitted run and advance past its slot, unless an edit moved
    the schedule's next slot meanwhile. One transaction, so a failure between
    the two writes cannot leave the slot to fire again."""
    schedule = forecast_schedules.c.id == row["id"]
    recorded = {
        "claimed_at": None,
        "active_job_id": job_id,
        "last_job_id": job_id,
        "last_run_issue_date": target.isoformat(),
        "last_checked_at": stamp,
        "waiting_since": None,
        "waiting_reason": None,
        "last_error": None,
        "updated_at": stamp,
    }
    async with get_db() as conn:
        await conn.execute(
            sa.update(forecast_schedules)
            .where(schedule, forecast_schedules.c.claimed_at == stamp)
            .values(**recorded)
        )
        await conn.execute(
            sa.update(forecast_schedules)
            .where(schedule, _still_targets(row))
            .values(**_advance(row, target))
        )


async def _fire(
    row: dict,
    target: date,
    now: datetime,
    *,
    only_active: bool = False,
    attribution: ledger.Attribution | None = None,
) -> ForecastOut:
    """Claim the schedule, submit the target issue date's forecast and record it.
    A failed submission releases the claim and re-raises."""
    stamp = now.isoformat()
    if not await _claim(row["id"], now, only_active=only_active):
        raise _ScheduleBusy
    try:
        forecast = await _submit_for_schedule(row, target, attribution)
    except BaseException:
        await _update(row["id"], {"claimed_at": None}, forecast_schedules.c.claimed_at == stamp)
        raise
    await _record_fired(row, target, forecast.id, stamp)
    return forecast


async def _settle(row: dict, job: dict | None, now: datetime) -> TickOutcome:
    """Release a schedule's finished run, counting a failure or completing the schedule."""
    values = _settled_values(row, job)
    settled = await _update(
        row["id"],
        {**values, "updated_at": now.isoformat()},
        forecast_schedules.c.active_job_id == row["active_job_id"],
    )
    return (_status_change(row, values) if settled else None) or "settled"


async def _settled_row(row: dict, now: datetime) -> dict:
    """The schedule with a finished run settled; 409 while its run is in flight."""
    if row["active_job_id"] is None:
        return row
    job = await job_access.fetch_job(row["active_job_id"])
    if job is not None and job["status"] in ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail=_IN_PROGRESS)
    await _settle(row, job, now)
    return await _load_row(row["id"])


# ---------------------------------------------------------------------------
# Public CRUD & actions
# ---------------------------------------------------------------------------


async def preview_schedule(
    body: SchedulePreviewRequest,
    user: AuthenticatedUser,
    *,
    today: date | None = None,
) -> SchedulePreviewOut:
    now = _now_utc() if today is None else datetime.combine(today, datetime.min.time(), tzinfo=UTC)
    spec = await _resolve_spec(body, user.id, now=now)
    first = spec.first_issue_date
    due = due_at(first, spec.init_source) if first else None
    return SchedulePreviewOut(
        is_blend=spec.request.blend_id is not None,
        **_cadence_fields(spec.cadence, spec.lead_day),
        init_source=spec.init_source,
        start_date=spec.start_date.isoformat(),
        end_date=spec.end_date.isoformat() if spec.end_date else None,
        first_issue_date=first.isoformat() if first else None,
        first_due_at=due.isoformat() if due else None,
        starts_immediately=due is not None and due <= now,
        resource_estimate=spec.resource_estimate,
    )


async def create_schedule(
    body: ScheduleCreateRequest,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> ScheduleOut:
    clock = now or _now_utc()
    if body.workspace_id and await workspaces.get_workspace(body.workspace_id, user.id) is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    spec = await _resolve_spec(body, user.id, now=clock)
    if spec.first_issue_date is None:
        raise HTTPException(
            status_code=422,
            detail="No scheduled issue dates fall within the configured start_date and end_date.",
        )
    schedule_id = str(uuid.uuid4())
    async with get_db() as conn:
        await conn.execute(
            sa.insert(forecast_schedules).values(
                id=schedule_id,
                user_id=user.id,
                workspace_id=body.workspace_id,
                name=(body.name or spec.name)[:_NAME_LIMIT],
                source_forecast_id=body.source_forecast_id,
                last_job_id=body.source_forecast_id,
                created_at=clock.isoformat(),
                updated_at=clock.isoformat(),
                **spec.stored_values(),
            )
        )
    await _start_first_run(schedule_id, clock)
    return _schedule_out(await _load_row(schedule_id), spec.resource_estimate)


async def _start_first_run(schedule_id: str, now: datetime) -> None:
    """Fire a new schedule whose first issue date is already due; the schedule is saved
    either way, so a failure here is left for the next scheduler tick to retry."""
    try:
        await _process_due_schedule(await _load_row(schedule_id), now, {})
    except Exception:  # noqa: BLE001 - the saved schedule must still be returned
        logger.exception("Could not start the first run of schedule %s", schedule_id)


async def list_schedules(
    user: AuthenticatedUser, *, workspace_id: str | None = None
) -> list[ScheduleOut]:
    await settle_finished_runs(_now_utc(), user_id=user.id)
    query = sa.select(forecast_schedules).where(forecast_schedules.c.user_id == user.id)
    if workspace_id is not None:
        query = query.where(forecast_schedules.c.workspace_id == workspace_id)
    query = query.order_by(forecast_schedules.c.created_at.desc())
    async with get_db() as conn:
        rows = (await conn.execute(query)).mappings().fetchall()
    return [_schedule_out(dict(row)) for row in rows]


async def _recent_runs(row: dict, limit: int = 20) -> list[ForecastOut]:
    """The schedule's latest forecasts, newest first."""
    known_ids = {row["active_job_id"], row["last_job_id"]} - {None}
    async with get_db() as conn:
        job_rows = (
            (
                await conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.user_id == row["user_id"], jobs.c.job_type == "forecast")
                    .order_by(jobs.c.created_at.desc())
                    .limit(200)
                )
            )
            .mappings()
            .fetchall()
        )
    runs = [
        dict(job)
        for job in job_rows
        if job["id"] in known_ids
        or json.loads(job["config_json"] or "{}").get("schedule_id") == row["id"]
    ]
    return [forecast_row_to_out(job, row["user_id"]) for job in runs[:limit]]


async def get_schedule(schedule_id: str, user: AuthenticatedUser) -> ScheduleDetailOut:
    await settle_finished_runs(_now_utc(), user_id=user.id)
    row = await _get_owned_schedule(schedule_id, user)
    return ScheduleDetailOut.model_validate(
        {**_schedule_fields(row), "recent_runs": await _recent_runs(row)}
    )


async def update_schedule(
    schedule_id: str,
    body: ScheduleUpdateRequest,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> ScheduleOut:
    clock = now or _now_utc()
    row = await _get_owned_schedule(schedule_id, user)
    try:
        values = _edited_values(row, body, clock.date())
    except ScheduleValidationError as exc:
        raise _unprocessable(exc) from exc
    if values.get("status") == "active" and values["next_issue_date"] is None:
        raise HTTPException(
            status_code=409,
            detail="Schedule has no remaining issue dates before end_date; extend end_date to resume.",
        )
    if _FORECAST_COLUMNS & values.keys():
        try:
            request = _forecast_request_from_row({**row, **values})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"]) from exc
        await _runnable_basis(request, row["user_id"])
    if values:
        await _update(schedule_id, {**values, "updated_at": clock.isoformat()})
    return _schedule_out(await _load_row(schedule_id))


async def delete_schedule(schedule_id: str, user: AuthenticatedUser) -> None:
    await _get_owned_schedule(schedule_id, user)
    async with get_db() as conn:
        await conn.execute(
            sa.delete(forecast_schedules).where(forecast_schedules.c.id == schedule_id)
        )


def _run_now_target(row: dict, today: date, *, force: bool) -> date:
    """Today's issue date, or the last one once the schedule has ended."""
    start = date.fromisoformat(row["start_date"])
    if today < start and not force:
        raise HTTPException(
            status_code=409, detail=f"Schedule does not start until {start.isoformat()}."
        )
    end = _end_date(row)
    return min(today, end) if end is not None else today


async def run_schedule_now(
    schedule_id: str,
    user: AuthenticatedUser,
    *,
    force: bool = False,
    now: datetime | None = None,
) -> RunNowOut:
    clock = now or _now_utc()
    row = await _get_owned_schedule(schedule_id, user)
    target = _run_now_target(row, clock.date(), force=force)
    forecast = await _run_now(row, target, clock, force=force)
    if forecast is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{row['init_source'].upper()} {target.isoformat()} 00Z "
                "initialization data is not yet available upstream."
            ),
        )
    return RunNowOut(schedule=_schedule_out(await _load_row(schedule_id)), forecast=forecast)


async def _run_now(
    row: dict,
    target: date,
    clock: datetime,
    *,
    force: bool,
    attribution: ledger.Attribution | None = None,
) -> ForecastOut | None:
    """Fire the schedule for `target` outside its cadence; None while that
    date's initialization data is not yet published (unless `force`)."""
    row = await _settled_row(row, clock)
    if not force and not await init_data_available(row["init_source"], target):
        await _update(
            row["id"], {"last_checked_at": clock.isoformat(), "updated_at": clock.isoformat()}
        )
        return None
    try:
        return await _fire(row, target, clock, attribution=attribution)
    except _ScheduleBusy as exc:
        raise HTTPException(status_code=409, detail=_IN_PROGRESS) from exc


async def _schedule_for_forecast(forecast: dict) -> dict | None:
    """The owner's schedule that submitted this forecast, or that was started from it."""
    schedule_id = json.loads(forecast["config_json"] or "{}").get("schedule_id")
    async with get_db() as conn:
        row = (
            (
                await conn.execute(
                    sa.select(forecast_schedules).where(
                        forecast_schedules.c.user_id == forecast["user_id"],
                        sa.or_(
                            forecast_schedules.c.id == schedule_id,
                            forecast_schedules.c.source_forecast_id == forecast["id"],
                        ),
                    )
                )
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


async def update_forecast(
    forecast_id: str,
    user_id: str,
    *,
    force: bool = False,
    attribution: ledger.Attribution,
) -> job_submission.ForecastRefreshOut:
    """The one "Update forecast", wherever it is asked for. A forecast whose
    schedule is running fires that schedule, so the schedule records the run and
    does not repeat it; any other forecast replays its saved settings."""
    forecast = await job_submission.readable_forecast(forecast_id, user_id)
    clock = _now_utc()
    schedule = await _schedule_for_forecast(forecast) if forecast["user_id"] == user_id else None
    if schedule is None or clock.date() < date.fromisoformat(schedule["start_date"]):
        return await job_submission.refresh_forecast_for_user(
            forecast_id, user_id, force=force, attribution=attribution
        )
    target = _run_now_target(schedule, clock.date(), force=force)
    latest = None if force else await _completed_run_for(schedule, target)
    if latest is not None:
        return job_submission.ForecastRefreshOut(
            forecast=forecast_row_to_out(latest, user_id), up_to_date=True
        )
    updated = await _run_now(schedule, target, clock, force=force, attribution=attribution)
    if updated is None:
        return job_submission.ForecastRefreshOut(
            forecast=forecast_row_to_out(forecast, user_id), up_to_date=True
        )
    return job_submission.ForecastRefreshOut(forecast=updated, up_to_date=False)


async def _completed_run_for(schedule: dict, target: date) -> dict | None:
    """The schedule's last run when it already covers ``target`` and finished well."""
    ran_through = schedule["last_run_issue_date"]
    if not schedule["last_job_id"] or not ran_through or date.fromisoformat(ran_through) < target:
        return None
    job = await job_access.fetch_job(schedule["last_job_id"])
    return job if job is not None and job["status"] == "complete" else None


# ---------------------------------------------------------------------------
# Scheduler tick
# ---------------------------------------------------------------------------


async def _finished_runs(user_id: str | None) -> list[tuple[dict, dict | None]]:
    """Schedules (the user's, else everyone's) whose in-flight run has finished
    (or vanished), with that run."""
    query = (
        sa.select(
            forecast_schedules,
            jobs.c.status.label("job_status"),
            jobs.c.error.label("job_error"),
        )
        .select_from(
            forecast_schedules.outerjoin(jobs, jobs.c.id == forecast_schedules.c.active_job_id)
        )
        .where(
            forecast_schedules.c.active_job_id.is_not(None),
            sa.or_(jobs.c.status.is_(None), jobs.c.status.not_in(ACTIVE_STATUSES)),
        )
    )
    if user_id is not None:
        query = query.where(forecast_schedules.c.user_id == user_id)
    async with get_db() as conn:
        rows = [dict(r) for r in (await conn.execute(query)).mappings().fetchall()]
    return [
        (
            row,
            {"status": row["job_status"], "error": row["job_error"]} if row["job_status"] else None,
        )
        for row in rows
    ]


async def settle_finished_runs(now: datetime, *, user_id: str | None = None) -> list[TickOutcome]:
    """Release every finished scheduled run, so a schedule never shows a run as
    in flight after it ended, whether or not a scheduler tick has run since."""
    return [await _settle(row, job, now) for row, job in await _finished_runs(user_id)]


async def _due_rows(now: datetime) -> list[dict]:
    query = sa.select(forecast_schedules).where(
        forecast_schedules.c.status == "active",
        forecast_schedules.c.active_job_id.is_(None),
        forecast_schedules.c.next_issue_date.is_not(None),
        forecast_schedules.c.next_due_at <= now.isoformat(),
    )
    async with get_db() as conn:
        return [dict(r) for r in (await conn.execute(query)).mappings().fetchall()]


async def _cached_availability(
    cache: dict[tuple[str, date], bool], init_source: str, issue_date: date
) -> bool:
    key = (init_source, issue_date)
    if key not in cache:
        cache[key] = await init_data_available(init_source, issue_date)
    return cache[key]


async def _wait(row: dict, target: date, now: datetime) -> TickOutcome:
    stamp = now.isoformat()
    await _update(
        row["id"],
        {
            "last_checked_at": stamp,
            "waiting_since": row["waiting_since"] or stamp,
            "waiting_reason": (
                f"Waiting for {row['init_source'].upper()} {target.isoformat()} 00Z "
                f"initialization data (last checked {now.strftime('%H:%M')} UTC)"
            ),
            "updated_at": stamp,
        },
    )
    return "waiting"


async def _skip(row: dict, target: date, now: datetime) -> TickOutcome:
    """Give up on a slot whose init data never arrived and move to the next one."""
    stamp = now.isoformat()
    values = {
        **_advance(row, target),
        "last_checked_at": stamp,
        "waiting_since": None,
        "waiting_reason": None,
        "last_error": (
            f"Skipped {target.isoformat()}: {row['init_source'].upper()} 00Z "
            f"initialization data was unavailable after {MISSING_DATA_TIMEOUT_HOURS}h."
        ),
        "updated_at": stamp,
    }
    if values["next_issue_date"] is None:
        values["status"] = "completed"
    await _update(row["id"], values, _still_targets(row))
    return _status_change(row, values) or "skipped"


def _submission_error(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    return "The scheduled forecast could not be submitted."


async def _record_submit_failure(row: dict, exc: Exception, now: datetime) -> TickOutcome:
    values = _failure_values(row, _submission_error(exc))
    await _update(
        row["id"], {**values, "last_checked_at": now.isoformat(), "updated_at": now.isoformat()}
    )
    return _status_change(row, values) or "error"


async def _process_due_schedule(
    row: dict, now: datetime, availability: dict[tuple[str, date], bool]
) -> TickOutcome:
    target = resolve_catchup_target(
        date.fromisoformat(row["next_issue_date"]),
        _cadence_from_row(row),
        init_source=row["init_source"],
        now=now,
        end_date=_end_date(row),
    )
    if target is None:
        return "not_due"
    if not await _cached_availability(availability, row["init_source"], target):
        if is_missing_data_stale(target, init_source=row["init_source"], now=now):
            return await _skip(row, target, now)
        return await _wait(row, target, now)
    try:
        await _fire(row, target, now, only_active=True)
    except _ScheduleBusy:
        return "busy"
    except Exception as exc:  # noqa: BLE001 - one schedule's failure must not stop the tick
        logger.exception("Scheduled forecast submission failed for schedule %s", row["id"])
        return await _record_submit_failure(row, exc, now)
    return "triggered"


def _tick_summary(checked: int, outcomes: Counter[TickOutcome]) -> SchedulerTickOut:
    return SchedulerTickOut(
        checked=checked,
        triggered=outcomes["triggered"],
        waiting=outcomes["waiting"],
        completed=outcomes["completed"],
        paused=outcomes["paused"],
        errors=outcomes["error"],
    )


async def run_scheduler_tick(*, now: datetime | None = None) -> SchedulerTickOut:
    """Settle finished scheduled runs, then fire due schedules whose init data is ready.

    Does nothing while forecasting or scheduling is switched off, for every
    caller (in-process loop, Cloud Scheduler). The tick acts for all users, so
    it asks for the widest audience: admins.
    """
    if not settings.forecast_scheduling_allowed(is_admin=True):
        return SchedulerTickOut()
    async with _TICK_LOCK:
        clock = now or _now_utc()
        outcomes = Counter(await settle_finished_runs(clock))
        due = await _due_rows(clock)
        availability: dict[tuple[str, date], bool] = {}
        outcomes.update([await _process_due_schedule(row, clock, availability) for row in due])
        return _tick_summary(len(due), outcomes)
