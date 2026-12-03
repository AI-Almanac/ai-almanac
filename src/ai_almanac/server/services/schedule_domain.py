"""Pure scheduling math for automatic forecast updates (Functional Core).

No database, HTTP, or wall-clock I/O lives here: every function takes explicit
dates/timestamps so scheduling semantics are deterministic and unit-testable.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    estimate_rollout,
)

CadenceKind = Literal["blend", "daily", "weekly", "weekdays"]
ScheduleStatus = Literal["active", "paused", "completed", "failed"]
InitTime = Literal["00", "12"]

PUBLISH_DELAY_HOURS: dict[str, int] = {
    "gfs": 4,
    "ifs": 6,
}

MISSING_DATA_TIMEOUT_HOURS = 48
MAX_CONSECUTIVE_FAILURES = 3
HEAVY_GPU_HOURS_PER_WEEK = 2.0
HEAVY_TOTAL_GPU_HOURS = 10.0

_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class ScheduleValidationError(ValueError):
    """Raised when schedule parameters violate domain constraints."""


@dataclass(frozen=True)
class CadenceSpec:
    """Validated cadence for a forecast schedule."""

    kind: CadenceKind
    weekdays: tuple[int, ...] = ()
    month_days: tuple[str, ...] = ()


@dataclass(frozen=True)
class CatchupResolution:
    """Resolved target issue date when one or more cadence slots are due."""

    target_date: date
    skipped_dates: tuple[date, ...] = ()


class ResourceEstimate(BaseModel):
    """Upfront GPU resource estimate and warning for a schedule."""

    gpu_minutes_per_run: int
    runs_per_week: float
    gpu_hours_per_week: float
    remaining_runs: int | None = None
    total_gpu_hours: float | None = None
    is_heavy: bool = False
    warning: str | None = None


def parse_init_time(value: str | None) -> InitTime:
    """Normalize an init-time string to UTC cycle hour ``"00"`` or ``"12"``."""
    if value is None or not str(value).strip():
        return "00"
    raw = str(value).strip().upper()
    if raw in ("0", "00", "00Z"):
        return "00"
    if raw in ("12", "12Z"):
        return "12"
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ScheduleValidationError(
            f"init_time must be '00' or '12' (UTC cycle hour), got {value!r}"
        ) from exc
    if parsed.hour == 0:
        return "00"
    if parsed.hour == 12:
        return "12"
    raise ScheduleValidationError(f"init_time must be '00' or '12' (UTC cycle hour), got {value!r}")


def publish_delay_hours(init_source: str) -> int:
    """Expected upstream publish lag (hours after init cycle) for an init source."""
    key = init_source.strip().lower()
    if key not in PUBLISH_DELAY_HOURS:
        known = ", ".join(sorted(PUBLISH_DELAY_HOURS))
        raise ScheduleValidationError(
            f"Unsupported init_source {init_source!r}; expected one of: {known}"
        )
    return PUBLISH_DELAY_HOURS[key]


def compute_next_due_at(issue_date: date, init_time: str, init_source: str) -> datetime:
    """UTC timestamp when upstream init data for ``issue_date`` is expected to be ready."""
    hour = int(parse_init_time(init_time))
    delay = publish_delay_hours(init_source)
    return datetime(
        issue_date.year, issue_date.month, issue_date.day, hour, tzinfo=UTC
    ) + timedelta(hours=delay)


def _validate_weekdays(raw: Sequence[int] | None) -> tuple[int, ...]:
    if not raw:
        raise ScheduleValidationError("At least one weekday (0=Mon..6=Sun) must be selected.")
    parsed: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 6:
            raise ScheduleValidationError(f"Weekdays must be integers in 0..6, got {item!r}")
        parsed.append(item)
    return tuple(sorted(set(parsed)))


def validate_cadence_and_lead_day(
    *,
    is_blend: bool,
    cadence_kind: CadenceKind | None,
    cadence_weekdays: Sequence[int] | None,
    lead_day: int | None,
    blend_weekdays: Sequence[int] = (),
    blend_month_days: Sequence[str] = (),
    default_weekday: int = 0,
) -> tuple[CadenceSpec, int]:
    """Enforce blend-lock vs standalone cadence and rollout horizon rules."""
    if is_blend:
        if cadence_kind is not None and cadence_kind != "blend":
            raise ScheduleValidationError(
                "Blend-backed schedules are locked to the blend's archive cadence."
            )
        if lead_day is not None and lead_day != CANONICAL_LEAD_DAY:
            raise ScheduleValidationError(
                f"Blend-backed schedules are locked to the canonical {CANONICAL_LEAD_DAY}-day rollout."
            )
        weekdays = tuple(sorted(set(blend_weekdays))) or (0, 3)
        month_days = tuple(sorted(set(blend_month_days)))
        return CadenceSpec(
            kind="blend", weekdays=weekdays, month_days=month_days
        ), CANONICAL_LEAD_DAY

    resolved_lead = CANONICAL_LEAD_DAY if lead_day is None else lead_day
    if isinstance(resolved_lead, bool) or not 1 <= resolved_lead <= CANONICAL_LEAD_DAY:
        raise ScheduleValidationError(
            f"lead_day must be between 1 and {CANONICAL_LEAD_DAY}, got {resolved_lead!r}"
        )

    resolved_kind: CadenceKind = cadence_kind or "weekly"
    if resolved_kind == "blend":
        raise ScheduleValidationError(
            "Standalone schedules cannot use 'blend' cadence; choose 'daily', 'weekly', or 'weekdays'."
        )
    if resolved_kind == "daily":
        return CadenceSpec(kind="daily"), resolved_lead
    if resolved_kind == "weekly":
        if cadence_weekdays is None:
            return CadenceSpec(kind="weekly", weekdays=(default_weekday,)), resolved_lead
        days = _validate_weekdays(cadence_weekdays)
        if len(days) != 1:
            raise ScheduleValidationError(
                "Weekly cadence requires exactly one weekday; use 'weekdays' for multiple days."
            )
        return CadenceSpec(kind="weekly", weekdays=days), resolved_lead
    if resolved_kind == "weekdays":
        return CadenceSpec(
            kind="weekdays", weekdays=_validate_weekdays(cadence_weekdays)
        ), resolved_lead

    raise ScheduleValidationError(f"Unknown cadence_kind: {resolved_kind!r}")


def describe_cadence(cadence: CadenceSpec, lead_day: int) -> str:
    """Short human-readable summary of a schedule's cadence and horizon."""
    if cadence.kind == "daily":
        return f"Daily, {lead_day}-day rollout"
    if cadence.kind == "weekly":
        day_name = _WEEKDAY_NAMES[cadence.weekdays[0]] if cadence.weekdays else "Mon"
        return f"Weekly ({day_name}), {lead_day}-day rollout"
    if cadence.kind == "weekdays":
        names = " & ".join(_WEEKDAY_NAMES[d] for d in cadence.weekdays)
        return f"Weekdays ({names}), {lead_day}-day rollout"
    if cadence.month_days:
        return f"Follows blend archive calendar, {lead_day}-day rollout"
    names = " & ".join(_WEEKDAY_NAMES[d] for d in (cadence.weekdays or (0, 3)))
    return f"Follows blend cadence ({names}), {lead_day}-day rollout"


def date_matches_cadence(candidate: date, cadence: CadenceSpec) -> bool:
    """Whether ``candidate`` is a scheduled issue date under ``cadence``."""
    if cadence.kind == "daily":
        return True
    if cadence.kind in ("weekly", "weekdays"):
        return candidate.weekday() in cadence.weekdays
    if cadence.month_days:
        return f"{candidate.month:02d}-{candidate.day:02d}" in cadence.month_days
    return candidate.weekday() in (cadence.weekdays or (0, 3))


def next_issue_date_on_or_after(
    candidate: date,
    cadence: CadenceSpec,
    *,
    end_date: date | None = None,
) -> date | None:
    """First cadence-matching issue date on or after ``candidate`` (and ``<= end_date``)."""
    if end_date is not None and candidate > end_date:
        return None
    # A calendar-date cadence repeats within 366 days at most.
    limit = (
        min(end_date, candidate + timedelta(days=366))
        if end_date
        else candidate + timedelta(days=366)
    )
    current = candidate
    while current <= limit:
        if date_matches_cadence(current, cadence):
            return current
        current += timedelta(days=1)
    return None


def next_issue_date_after(
    current: date,
    cadence: CadenceSpec,
    *,
    end_date: date | None = None,
) -> date | None:
    """First cadence-matching issue date strictly after ``current`` (and ``<= end_date``)."""
    return next_issue_date_on_or_after(current + timedelta(days=1), cadence, end_date=end_date)


def enumerate_issue_dates(
    start_date: date,
    end_date: date,
    cadence: CadenceSpec,
) -> list[date]:
    """Every cadence-matching issue date in ``[start_date, end_date]``."""
    if start_date > end_date:
        return []
    dates: list[date] = []
    current = next_issue_date_on_or_after(start_date, cadence, end_date=end_date)
    while current is not None:
        dates.append(current)
        current = next_issue_date_after(current, cadence, end_date=end_date)
    return dates


def resolve_catchup_target(
    next_issue_date: date,
    cadence: CadenceSpec,
    *,
    init_time: str,
    init_source: str,
    now: datetime,
    end_date: date | None = None,
) -> CatchupResolution | None:
    """Select the single target issue date to run at ``now``, coalescing missed slots.

    Returns ``None`` if ``next_issue_date`` is not yet due at ``now``.
    When multiple cadence slots elapsed while the server was offline, returns the
    latest eligible date ``<= min(now.date(), end_date)`` whose publish lag has
    elapsed, along with any earlier skipped slots.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    horizon = min(now.date(), end_date) if end_date is not None else now.date()
    if next_issue_date > horizon:
        return None

    due_dates: list[date] = []
    current: date | None = next_issue_date
    while current is not None and current <= horizon:
        if compute_next_due_at(current, init_time, init_source) <= now:
            due_dates.append(current)
        else:
            break
        current = next_issue_date_after(current, cadence, end_date=horizon)

    if not due_dates:
        return None
    return CatchupResolution(target_date=due_dates[-1], skipped_dates=tuple(due_dates[:-1]))


def is_missing_data_stale(
    target_issue_date: date,
    cadence: CadenceSpec,
    *,
    init_time: str,
    init_source: str,
    now: datetime,
    end_date: date | None = None,
) -> bool:
    """Whether waiting on ``target_issue_date`` should give up and advance.

    True once ``now`` is more than 48 hours past the slot's expected publish time,
    or once a newer cadence slot has itself become due.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    due_at = compute_next_due_at(target_issue_date, init_time, init_source)
    if now - due_at > timedelta(hours=MISSING_DATA_TIMEOUT_HOURS):
        return True
    following = next_issue_date_after(target_issue_date, cadence, end_date=end_date)
    return following is not None and compute_next_due_at(following, init_time, init_source) <= now


def _runs_per_week(
    cadence: CadenceSpec,
    start_date: date,
    end_date: date | None,
) -> float:
    if cadence.kind == "daily":
        return 7.0
    if cadence.kind == "weekly":
        return 1.0
    if cadence.kind == "weekdays":
        return float(len(cadence.weekdays))
    if cadence.month_days and end_date is not None and end_date >= start_date:
        span_days = max(7, (end_date - start_date).days + 1)
        count = len(enumerate_issue_dates(start_date, end_date, cadence))
        return round(count * 7.0 / span_days, 2)
    return float(len(cadence.weekdays) or 2)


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
        remaining_runs = len(enumerate_issue_dates(effective_start, end_date, cadence))
        total_gpu_hours = round((gpu_minutes_per_run * remaining_runs) / 60.0, 2)

    has_ensemble = any(model_ensembles)
    reasons: list[str] = []
    if cadence.kind == "daily" and has_ensemble:
        reasons.append("daily ensemble rollouts require sustained GPU time")
    if gpu_hours_per_week > HEAVY_GPU_HOURS_PER_WEEK:
        reasons.append(f"~{gpu_hours_per_week:.1f} GPU-hours/week")
    if total_gpu_hours is not None and total_gpu_hours > HEAVY_TOTAL_GPU_HOURS:
        reasons.append(f"~{total_gpu_hours:.1f} total GPU-hours across {remaining_runs} runs")

    is_heavy = bool(reasons)
    warning = (
        f"Heavy GPU workload ({'; '.join(reasons)}). On a single-GPU machine this may queue behind other jobs."
        if is_heavy
        else None
    )
    return ResourceEstimate(
        gpu_minutes_per_run=gpu_minutes_per_run,
        runs_per_week=runs_per_week,
        gpu_hours_per_week=gpu_hours_per_week,
        remaining_runs=remaining_runs,
        total_gpu_hours=total_gpu_hours,
        is_heavy=is_heavy,
        warning=warning,
    )
