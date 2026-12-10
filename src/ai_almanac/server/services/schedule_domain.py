"""Pure scheduling math for automatic forecast updates (Functional Core).

No database, HTTP, or wall-clock I/O lives here: every function takes explicit
dates/timestamps so scheduling semantics are deterministic and unit-testable.
Every schedule targets the 00Z analysis of its issue date, the time a rollout
starts from.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    INIT_DATA_FEEDS,
    estimate_rollout,
)

CadenceKind = Literal["blend", "daily", "weekly", "weekdays"]
ScheduleStatus = Literal["active", "paused", "completed"]
Weekday = Annotated[int, Field(ge=0, le=6, description="Python numbering: Monday is 0")]
LeadDay = Annotated[int, Field(ge=1, le=CANONICAL_LEAD_DAY)]

MISSING_DATA_TIMEOUT_HOURS = 48
MAX_CONSECUTIVE_FAILURES = 3
HEAVY_GPU_HOURS_PER_WEEK = 2.0
HEAVY_TOTAL_GPU_HOURS = 10.0

_DAY = timedelta(days=1)
# Every cadence repeats within a year, so an open-ended search stops there.
_CADENCE_PERIOD = timedelta(days=366)
_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class ScheduleValidationError(ValueError):
    """Raised when schedule parameters violate domain constraints."""


@dataclass(frozen=True)
class CadenceSpec:
    """Validated cadence for a forecast schedule."""

    kind: CadenceKind
    weekdays: tuple[int, ...] = ()
    month_days: tuple[str, ...] = ()


class ResourceEstimate(BaseModel):
    """Upfront GPU resource estimate and warning for a schedule."""

    gpu_minutes_per_run: int
    runs_per_week: float
    gpu_hours_per_week: float
    remaining_runs: int | None = None
    total_gpu_hours: float | None = None
    is_heavy: bool = False
    warning: str | None = None


def due_at(issue_date: date, init_source: str) -> datetime:
    """UTC time the issue date's 00Z analysis is expected upstream."""
    midnight = datetime(issue_date.year, issue_date.month, issue_date.day, tzinfo=UTC)
    return midnight + timedelta(hours=INIT_DATA_FEEDS[init_source].publish_delay_hours)


def validate_cadence_and_lead_day(
    *,
    cadence_kind: CadenceKind | None,
    cadence_weekdays: Sequence[int] | None,
    lead_day: int | None,
    blend_cadence: CadenceSpec | None = None,
    default_weekday: int = 0,
) -> tuple[CadenceSpec, int]:
    """Enforce blend-lock vs standalone cadence and rollout horizon rules.

    ``blend_cadence`` is the blend archive's calendar; when given, the schedule
    is blend-backed and runs on that calendar and the canonical horizon, so
    weekdays are ignored and any other cadence kind or horizon is refused.
    """
    if blend_cadence is not None:
        return _locked_blend_cadence(blend_cadence, cadence_kind, lead_day), CANONICAL_LEAD_DAY
    resolved_lead = CANONICAL_LEAD_DAY if lead_day is None else lead_day
    return _standalone_cadence(cadence_kind, cadence_weekdays, default_weekday), resolved_lead


def _locked_blend_cadence(
    blend_cadence: CadenceSpec, cadence_kind: CadenceKind | None, lead_day: int | None
) -> CadenceSpec:
    if cadence_kind not in (None, "blend"):
        raise ScheduleValidationError(
            "Blend-backed schedules are locked to the blend's archive cadence."
        )
    if lead_day not in (None, CANONICAL_LEAD_DAY):
        raise ScheduleValidationError(
            f"Blend-backed schedules are locked to the canonical {CANONICAL_LEAD_DAY}-day rollout."
        )
    return blend_cadence


def _standalone_cadence(
    cadence_kind: CadenceKind | None,
    cadence_weekdays: Sequence[int] | None,
    default_weekday: int,
) -> CadenceSpec:
    kind = cadence_kind or "weekly"
    if kind == "blend":
        raise ScheduleValidationError(
            "Standalone schedules cannot use 'blend' cadence; choose 'daily', 'weekly', or 'weekdays'."
        )
    if kind == "daily":
        return CadenceSpec(kind="daily")
    weekdays = tuple(sorted(set(cadence_weekdays or ())))
    if kind == "weekly":
        if cadence_weekdays is None:
            return CadenceSpec(kind="weekly", weekdays=(default_weekday,))
        if len(weekdays) != 1:
            raise ScheduleValidationError(
                "Weekly cadence requires exactly one weekday; use 'weekdays' for multiple days."
            )
    elif not weekdays:
        raise ScheduleValidationError("At least one weekday (0=Mon..6=Sun) must be selected.")
    return CadenceSpec(kind=kind, weekdays=weekdays)


def describe_cadence(cadence: CadenceSpec, lead_day: int) -> str:
    """Short human-readable summary of a schedule's cadence and horizon."""
    names = " & ".join(_WEEKDAY_NAMES[d] for d in cadence.weekdays)
    if cadence.kind == "daily":
        return f"Daily, {lead_day}-day rollout"
    if cadence.kind == "weekly":
        return f"Weekly ({names}), {lead_day}-day rollout"
    if cadence.kind == "weekdays":
        return f"Weekdays ({names}), {lead_day}-day rollout"
    if cadence.month_days:
        return f"Follows blend archive calendar, {lead_day}-day rollout"
    return f"Follows blend cadence ({names}), {lead_day}-day rollout"


def date_matches_cadence(candidate: date, cadence: CadenceSpec) -> bool:
    """Whether ``candidate`` is a scheduled issue date under ``cadence``.

    A blend archive with a calendar schedule runs on those month-days, as the
    forecast pipeline's season plan does; otherwise it runs on its weekdays.
    """
    if cadence.kind == "daily":
        return True
    if cadence.month_days:
        return f"{candidate.month:02d}-{candidate.day:02d}" in cadence.month_days
    return candidate.weekday() in cadence.weekdays


def issue_dates(start: date, cadence: CadenceSpec, end: date | None = None) -> Iterator[date]:
    """Cadence-matching issue dates in ``[start, end]`` (the coming year when open-ended)."""
    last = end if end is not None else start + _CADENCE_PERIOD
    current = start
    while current <= last:
        if date_matches_cadence(current, cadence):
            yield current
        current += _DAY


def first_issue_date(start: date, cadence: CadenceSpec, end: date | None = None) -> date | None:
    """The first cadence-matching issue date on or after ``start`` (and ``<= end``)."""
    return next(issue_dates(start, cadence, end), None)


def following_issue_date(day: date, cadence: CadenceSpec, end: date | None = None) -> date | None:
    """The first cadence-matching issue date strictly after ``day`` (and ``<= end``)."""
    return first_issue_date(day + _DAY, cadence, end)


def resolve_catchup_target(
    next_issue_date: date,
    cadence: CadenceSpec,
    *,
    init_source: str,
    now: datetime,
    end_date: date | None = None,
) -> date | None:
    """The single issue date to run at ``now``, coalescing missed slots.

    The latest slot from ``next_issue_date`` through ``min(today, end_date)``
    whose init data is due, so a machine booting after downtime runs once
    rather than working through a backlog. None when nothing is due yet.
    """
    horizon = min(now.date(), end_date) if end_date is not None else now.date()
    target = None
    for candidate in issue_dates(next_issue_date, cadence, horizon):
        if due_at(candidate, init_source) > now:
            break
        target = candidate
    return target


def is_missing_data_stale(target_issue_date: date, *, init_source: str, now: datetime) -> bool:
    """Whether waiting on a slot's init data should give up and advance."""
    return now - due_at(target_issue_date, init_source) > timedelta(
        hours=MISSING_DATA_TIMEOUT_HOURS
    )


def _runs_per_week(cadence: CadenceSpec, start_date: date, end_date: date | None) -> float:
    if cadence.kind == "daily":
        return 7.0
    if cadence.month_days and end_date is not None:
        span_days = max(7, (end_date - start_date).days + 1)
        count = sum(1 for _ in issue_dates(start_date, cadence, end_date))
        return round(count * 7.0 / span_days, 2)
    return float(len(cadence.weekdays))


def estimate_schedule_resources(
    *,
    model_ensembles: Sequence[bool],
    lead_day: int,
    cadence: CadenceSpec,
    start_date: date,
    end_date: date | None,
    today: date | None = None,
) -> ResourceEstimate:
    """Estimate per-run and recurring GPU load, flagging heavy local schedules."""
    scale = lead_day / CANONICAL_LEAD_DAY
    gpu_minutes_per_run = sum(
        max(1, round(estimate_rollout(1, ensemble=is_ens).gpu_minutes * scale))
        for is_ens in model_ensembles
    )
    runs_per_week = _runs_per_week(cadence, start_date, end_date)
    gpu_hours_per_week = round((gpu_minutes_per_run * runs_per_week) / 60.0, 2)

    remaining_runs: int | None = None
    total_gpu_hours: float | None = None
    if end_date is not None:
        effective_start = max(start_date, today) if today is not None else start_date
        remaining_runs = sum(1 for _ in issue_dates(effective_start, cadence, end_date))
        total_gpu_hours = round((gpu_minutes_per_run * remaining_runs) / 60.0, 2)

    reasons: list[str] = []
    if cadence.kind == "daily" and any(model_ensembles):
        reasons.append("daily ensemble rollouts require sustained GPU time")
    if gpu_hours_per_week > HEAVY_GPU_HOURS_PER_WEEK:
        reasons.append(f"~{gpu_hours_per_week:.1f} GPU-hours/week")
    if total_gpu_hours is not None and total_gpu_hours > HEAVY_TOTAL_GPU_HOURS:
        reasons.append(f"~{total_gpu_hours:.1f} total GPU-hours across {remaining_runs} runs")

    warning = (
        f"Heavy GPU workload ({'; '.join(reasons)}). On a single-GPU machine this may queue behind other jobs."
        if reasons
        else None
    )
    return ResourceEstimate(
        gpu_minutes_per_run=gpu_minutes_per_run,
        runs_per_week=runs_per_week,
        gpu_hours_per_week=gpu_hours_per_week,
        remaining_runs=remaining_runs,
        total_gpu_hours=total_gpu_hours,
        is_heavy=bool(reasons),
        warning=warning,
    )
