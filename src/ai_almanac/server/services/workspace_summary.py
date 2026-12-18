"""The facts a forecaster wants before opening any file: where the season stands, what
the workspace is set up for, the latest forecast, and the headline skill behind it.

Pure functions build the summary from plain job rows and the small CSVs a run
publishes; the shell at the bottom reads those rows. A headline that cannot be read
(outputs gone, a run that wrote nothing) is left out rather than failing the page.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import math
import re
from collections import Counter
from collections.abc import Mapping
from datetime import date
from typing import Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict

from ai_almanac.server import tables
from ai_almanac.server.db import get_db

from . import blend_summaries, derived_outputs, metrics, workspace_display, workspaces
from .area_summaries import WEEKLY_COLUMNS
from .artifacts import list_job_artifacts
from .blend_forecast import WEEKLY_PROBABILITIES_CSV
from .focus_area import CellCoverage, country_of
from .forecast_pipeline import PlanError, SeasonPlan
from .job_submission import years_or_empty
from .metrics import JobMetrics
from .region_catalog import get_region
from .run_summaries import FINISHED, focus_area_of
from .seasons import SeasonPhase, default_season, resolve_season, spoken_date
from .skill_files import window_start
from .workspace_settings import WorkspaceSettings, get_settings

logger = logging.getLogger(__name__)

_WEEKLY_BLEND_MODEL = "blended_model"
_CLIMATOLOGY = "climatology"
_MEAN_MAE = "mean_mae"
_HEADLINE_WINDOW = "1-15"


class SeasonSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    year: int
    # The season and its year as people say them: `Kiremt 2026`, `Winter 2026–27`.
    label: str
    phase: SeasonPhase
    first_issue_date: date
    # What ``first_issue_date`` is, in words to show beside the season's name.
    starts_label: str
    last_issue_date: date
    issued_through: date | None
    days_until_start: int | None
    # True when no season is set on the workspace and the platform defaults frame it.
    is_default: bool


class SetupSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    region: str | None
    observations: str | None
    models: list[str]


class ForecastSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["forecast"] = "forecast"
    job_id: str
    status: str
    blended: bool
    blend_name: str | None
    first_issue_date: date | None
    last_issue_date: date | None
    issue_dates: int
    created_at: str


class BlendSkill(BaseModel):
    """The newest trained blend's pooled skill against Traditional Climatology."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["blend"] = "blend"
    job_id: str
    name: str
    rps_skill: float | None
    brier_skill: float | None
    holdout_years: str | None


class BenchmarkSkill(BaseModel):
    """The best model of the newest benchmark run, by mean onset error."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["benchmark"] = "benchmark"
    job_id: str
    model: str
    mae_days: float
    climatology_mae_days: float | None
    window: str
    coverage: CellCoverage | None = None


JobHeadline = BlendSkill | BenchmarkSkill | ForecastSummary
"""What a result row leads with: a blend's skill, a benchmark run's best model (on
that model's job), or a forecast's issue dates."""


class WorkspaceSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    season: SeasonSummary
    setup: SetupSummary
    latest_forecast: ForecastSummary | None
    skill: BlendSkill | BenchmarkSkill | None


# --- functional core ----------------------------------------------------------


def season_summary(
    settings: WorkspaceSettings, today: date, country: str | None = None
) -> SeasonSummary:
    """Where the workspace's season stands, in the year it chose (else this calendar
    year). With no season of its own, the workspace works in the one usual in ``country``."""
    window = settings.season or default_season(country)
    state = resolve_season(window, today, settings.season_year)
    return SeasonSummary(
        name=window.name,
        year=state.year,
        label=state.label,
        phase=state.phase,
        first_issue_date=state.first_issue_date,
        starts_label=f"starts {spoken_date(window.starts)}",
        last_issue_date=state.last_issue_date,
        issued_through=state.issued_through,
        days_until_start=state.days_until_start,
        is_default=settings.season is None,
    )


def newest(jobs: list[dict], job_type: str, *, finished: bool = False) -> dict | None:
    """The most recently created job of one type, optionally only a finished one."""
    wanted = [
        job
        for job in jobs
        if job["job_type"] == job_type and (not finished or job["status"] == FINISHED)
    ]
    return max(wanted, key=lambda job: job["created_at"], default=None)


def most_common_region(jobs: list[dict]) -> str | None:
    regions = Counter(
        job["config"].get("region_id") for job in jobs if job["config"].get("region_id")
    )
    return regions.most_common(1)[0][0] if regions else None


def observations_name(jobs: list[dict]) -> str | None:
    for job in sorted(jobs, key=lambda job: job["created_at"], reverse=True):
        config = job["config"]
        name = config.get("obs_dataset_name") or (config.get("dataset_config") or {}).get(
            "source_name"
        )
        if name:
            return str(name)
    return None


def _model_key(name: str) -> str:
    """One key for a model however a run wrote its name: its letters and digits, so
    "Graphcast 0.25" and "graphcast_0_25" match."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def model_names(jobs: list[dict]) -> list[str]:
    """Every model the runs scored or blended, each once, display names winning."""
    by_key: dict[str, str] = {}
    for job in sorted(jobs, key=lambda job: job["created_at"]):
        config = job["config"]
        if job["job_type"] == "benchmark" and (
            name := workspace_display.model_display_name(config)
        ):
            by_key[_model_key(name)] = name
        for name in config.get("model_names") or []:
            by_key.setdefault(_model_key(str(name)), str(name))
    return sorted(by_key.values(), key=str.lower)


def setup_summary(jobs: list[dict], region_name: str | None) -> SetupSummary:
    return SetupSummary(
        region=region_name, observations=observations_name(jobs), models=model_names(jobs)
    )


class IssueDates(BaseModel):
    """When a forecast was issued: its first and last issue date, and how many there were."""

    model_config = ConfigDict(frozen=True)

    first: date | None = None
    last: date | None = None
    count: int = 0


NO_ISSUE_DATES = IssueDates()


def issue_dates_of(csv_text: str) -> IssueDates:
    """The issue dates in a probabilities table, read from its time column alone: the
    table has a row per cell and date, so parsing every probability would be wasted."""
    rows = csv.reader(io.StringIO(csv_text))
    header = next(rows, [])
    if "time" not in header or not set(WEEKLY_COLUMNS) <= set(header):
        return NO_ISSUE_DATES
    column = header.index("time")
    days = sorted({row[column] for row in rows if len(row) > column})
    try:
        first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    except (IndexError, ValueError):
        return NO_ISSUE_DATES
    return IssueDates(first=first, last=last, count=len(days))


def planned_issue_dates(config: Mapping) -> IssueDates:
    """Every issue date any model's rollout is planned for, from the season plan
    frozen at submission; a forecast queued before plans existed has none."""
    try:
        plan = SeasonPlan.parse(config.get("season_plan"))
    except PlanError:
        return NO_ISSUE_DATES
    days = sorted({day for run in plan.runs for day in run.issue_dates})
    return IssueDates(first=days[0], last=days[-1], count=len(days))


def forecast_summary(job: dict, blend_name: str | None, issued: IssueDates) -> ForecastSummary:
    return ForecastSummary(
        job_id=job["id"],
        status=job["status"],
        blended=bool(job["config"].get("blend_id")),
        blend_name=blend_name,
        first_issue_date=issued.first,
        last_issue_date=issued.last,
        issue_dates=issued.count,
        created_at=job["created_at"],
    )


def _year_spans(years: set[int]) -> str:
    spans: list[tuple[int, int]] = []
    for year in sorted(years):
        if spans and year == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], year)
        else:
            spans.append((year, year))
    return ", ".join(workspace_display.range_label(span) or "" for span in spans)


def _score(value: str | None) -> float | None:
    try:
        parsed = float(value or "")
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def holdout_years(config: dict, yearly_csv: str = "") -> str | None:
    params = config.get("blend_params") or {}
    cv = set(years_or_empty(params.get("cv_holdout_years")))
    held = set(years_or_empty(params.get("true_holdout_years")))
    scored = {
        int(year)
        for row in csv.DictReader(io.StringIO(yearly_csv))
        if row.get("model") == _WEEKLY_BLEND_MODEL
        and (year := row.get("year") or "").isdigit()
        and len(year) == 4
        and any(_score(row.get(metric)) is not None for metric in ("rps", "brier", "auc"))
    }
    years = scored or (cv | held)
    groups = [
        (years & cv, "cross-validation"),
        (years & held, "true holdout"),
        (years - cv - held, "scored"),
    ]
    label = " · ".join(f"{_year_spans(group)} ({kind})" for group, kind in groups if group)
    if not label:
        return None
    return label if scored else f"Planned {label}"


def blend_skill(job: dict, pooled_csv: str, yearly_csv: str = "") -> BlendSkill | None:
    """The week-level blend's pooled skill row; None when the run has no such row."""
    for row in csv.DictReader(io.StringIO(pooled_csv)):
        if row.get("model") != _WEEKLY_BLEND_MODEL:
            continue
        rps = _score(row.get("rps_skill"))
        brier = _score(row.get("brier_skill"))
        if rps is None and brier is None:
            return None
        return BlendSkill(
            job_id=job["id"],
            name=workspace_display.job_name(job["config"]) or "Blend",
            rps_skill=rps,
            brier_skill=brier,
            holdout_years=holdout_years(job["config"], yearly_csv),
        )
    return None


def headline_window(metrics: list[JobMetrics]) -> str | None:
    windows = {w.window for m in metrics for w in m.windows}
    if _HEADLINE_WINDOW in windows:
        return _HEADLINE_WINDOW
    return min(windows, key=window_start) if windows else None


def benchmark_model_names(jobs: list[dict]) -> dict[str, str]:
    """Each benchmark job's model by the name the product gives it, keyed by job id: a
    job's metrics name its model by the identifier ROMP was handed."""
    return {
        job["id"]: name
        for job in jobs
        if (name := workspace_display.model_display_name(job["config"]))
    }


def benchmark_model_ids(jobs: list[dict]) -> dict[str, str]:
    """For a custom reference, only the configured forecast can supply the score."""
    return {
        job["id"]: config["model_name"]
        for job in jobs
        if (config := job["config"]).get("model_name")
        and (
            config.get("ref_model") or (config.get("romp_params") or {}).get("ref_model_source_id")
        )
    }


def benchmark_skill(
    metrics_by_job: Mapping[str, JobMetrics | None],
    model_names: Mapping[str, str] | None = None,
    model_ids: Mapping[str, str] | None = None,
) -> BenchmarkSkill | None:
    """The model with the lowest mean onset error over the shortest lead window, by its
    display name in ``model_names`` (keyed by job id) where that has one."""
    available = [result for result in metrics_by_job.values() if result is not None]
    if len(available) != len(metrics_by_job):
        return None
    window = headline_window(available)
    if window is None:
        return None
    models: list[tuple[float, str, str]] = []
    coverage: dict[str, CellCoverage | None] = {}
    baselines: dict[str, tuple[float, CellCoverage | None]] = {}
    unknown_sample = False
    for job_id, job_metrics in metrics_by_job.items():
        if job_metrics is None:
            return None
        rows = [row for row in job_metrics.windows if row.window == window]
        forecasts = [row for row in rows if row.model.lower() != _CLIMATOLOGY]
        if len(forecasts) > 1 or job_id in (model_ids or {}):
            name = (model_ids or {}).get(job_id) or (model_names or {}).get(job_id)
            forecasts = [row for row in forecasts if row.model == name]
        if len(forecasts) != 1 or _MEAN_MAE not in forecasts[0].metrics:
            return None
        forecast = forecasts[0]
        if forecast.coverage_unavailable:
            if len(metrics_by_job) > 1:
                return None
            unknown_sample = True
        coverage[job_id] = forecast.coverage_by_metric.get(_MEAN_MAE, forecast.coverage)
        models.append((forecast.metrics[_MEAN_MAE].mean, forecast.model, job_id))
        for row in rows:
            if (
                row.model.lower() == _CLIMATOLOGY
                and not row.coverage_unavailable
                and _MEAN_MAE in row.metrics
            ):
                cells = row.coverage_by_metric.get(_MEAN_MAE, row.coverage)
                baselines[job_id] = (row.metrics[_MEAN_MAE].mean, cells)
    if not models:
        return None
    mae, model, job_id = min(models)
    if any(value != coverage[job_id] for value in coverage.values()):
        return None
    baseline = None if unknown_sample else baselines.get(job_id)
    climatology = baseline[0] if baseline and baseline[1] == coverage[job_id] else None
    return BenchmarkSkill(
        job_id=job_id,
        model=(model_names or {}).get(job_id, model),
        mae_days=round(mae, 1),
        coverage=coverage[job_id],
        climatology_mae_days=None if climatology is None else round(climatology, 1),
        window=window,
    )


# --- imperative shell ---------------------------------------------------------


async def _linked_jobs(workspace_id: str) -> list[dict]:
    return await workspaces.job_rows(
        workspaces.in_workspace(workspace_id), extra=(tables.jobs.c.metrics_cache,)
    )


async def _job_config(job_id: str) -> dict:
    async with get_db() as conn:
        raw = await conn.execute(
            sa.select(tables.jobs.c.config_json).where(tables.jobs.c.id == job_id)
        )
    return tables.json_col(raw.scalar_one_or_none(), {})


# Bump the version when IssueDates changes shape; every forecast then rebuilds it once.
FORECAST_ISSUE_DATES = "forecast_issue_dates.v1.json"


async def _issue_dates(job_id: str) -> IssueDates:
    """A finished forecast's issue dates, worked out from its probabilities table on
    first read and stored beside it: the table is large and never changes."""
    from .storage import get_storage

    def build() -> bytes | None:
        text = get_storage().read_result_text(job_id, "output", WEEKLY_PROBABILITIES_CSV)
        return None if text is None else issue_dates_of(text).model_dump_json().encode()

    try:
        stored = await derived_outputs.load_or_build(job_id, FORECAST_ISSUE_DATES, build)
    except Exception:  # a headline is never worth failing the page over
        logger.warning("Could not read the issue dates of forecast %s", job_id)
        return NO_ISSUE_DATES
    return IssueDates.model_validate_json(stored) if stored else NO_ISSUE_DATES


async def _forecast_of(job: dict) -> ForecastSummary:
    """A blended forecast's issue dates are the ones its finished probabilities table
    scored; until then, and for a raw forecast, they are the ones its plan rolls out."""
    config = job["config"]
    blend_id = config.get("blend_id")
    blend_name = workspace_display.job_name(await _job_config(blend_id)) if blend_id else None
    scored = blend_id and job["status"] == FINISHED
    issued = await _issue_dates(job["id"]) if scored else planned_issue_dates(config)
    return forecast_summary(job, blend_name, issued)


async def _latest_forecast(jobs: list[dict]) -> ForecastSummary | None:
    job = newest(jobs, "forecast")
    return None if job is None else await _forecast_of(job)


async def _blend_skill_of(blend: dict) -> BlendSkill | None:
    try:
        artifacts = await list_job_artifacts(blend["id"])
        weekly = [
            a for a in artifacts if not a["filename"].startswith(blend_summaries.DAY_LEVEL_PREFIX)
        ]
    except Exception:
        logger.warning("Could not list the summaries of blend %s", blend["id"])
        return None

    async def read(table: blend_summaries.SummaryTable) -> str:
        try:
            return await blend_summaries.read_summary(blend["id"], weekly, table)
        except Exception:
            logger.warning("Could not read the %s summary of blend %s", table, blend["id"])
            return ""

    pooled, yearly = await asyncio.gather(read("pooled"), read("yearly"))
    return blend_skill(blend, pooled, yearly)


async def _job_metrics(job: dict) -> JobMetrics | None:
    try:
        return await metrics.job_metrics(job["id"], job.get("metrics_cache"), config=job["config"])
    except Exception:
        logger.warning("Could not compute metrics of job %s for the summary", job["id"])
        return None


def _run_key(job: dict) -> str:
    return job["run_id"] or job["id"]


def finished_benchmark_runs(jobs: list[dict]) -> dict[str, list[dict]]:
    """Finished benchmark jobs grouped by the run they were submitted in."""
    runs: dict[str, list[dict]] = {}
    for job in jobs:
        if job["job_type"] == "benchmark" and job["status"] == FINISHED:
            runs.setdefault(_run_key(job), []).append(job)
    return runs


async def _skill(jobs: list[dict]) -> BlendSkill | BenchmarkSkill | None:
    blend = newest(jobs, "blend", finished=True)
    if blend is not None and (skill := await _blend_skill_of(blend)):
        return skill
    benchmark = newest(jobs, "benchmark", finished=True)
    if benchmark is None:
        return None
    run = finished_benchmark_runs(jobs)[_run_key(benchmark)]
    by_job = {job["id"]: await _job_metrics(job) for job in run}
    return benchmark_skill(by_job, benchmark_model_names(run), benchmark_model_ids(run))


async def job_headlines(workspace_id: str) -> dict[str, JobHeadline]:
    """One headline per result row, keyed by job id: every finished blend's skill,
    every forecast's issue dates, and each finished benchmark run's best model, on
    that model's job. Benchmarks use only metrics already computed, so listing a
    workspace never opens a NetCDF."""
    jobs = await _linked_jobs(workspace_id)
    headlines: dict[str, JobHeadline] = {}
    for job in jobs:
        if job["job_type"] == "blend" and job["status"] == FINISHED:
            if skill := await _blend_skill_of(job):
                headlines[job["id"]] = skill
        elif job["job_type"] == "forecast":
            headlines[job["id"]] = await _forecast_of(job)
    for run in finished_benchmark_runs(jobs).values():
        cached = {
            job["id"]: metrics.cached_job_metrics(
                job.get("metrics_cache"), area=focus_area_of(job["config"]), allow_unsigned=True
            )
            for job in run
        }
        best = benchmark_skill(cached, benchmark_model_names(run), benchmark_model_ids(run))
        if best:
            headlines[best.job_id] = best
    return headlines


async def summarize(workspace_id: str, today: date | None = None) -> WorkspaceSummary:
    jobs = await _linked_jobs(workspace_id)
    region_id = most_common_region(jobs)
    region = await get_region(region_id) if region_id else None
    region_name = (region or {}).get("display_name") or (
        workspace_display.region_name(next(iter(jobs))["config"]) if jobs else None
    )
    settings = await get_settings(workspace_id)
    # The workspace's own area says where it works; failing that, its runs' region does.
    country = country_of(settings.study_area, region)
    return WorkspaceSummary(
        season=season_summary(settings, today or date.today(), country),
        setup=setup_summary(jobs, region_name),
        latest_forecast=await _latest_forecast(jobs),
        skill=await _skill(jobs),
    )
