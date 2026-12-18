"""Benchmark job submission: validation, config assembly, quota, and dispatch.

Shared by the HTTP route (POST /jobs) and the chat benchmark tools, so the
chat path enforces exactly the same source checks, region resolution, and
per-user quota as direct submission. Raises HTTPException — both callers
surface the errors to an HTTP client.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, NamedTuple, Self

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from ai_almanac.server.db import get_db, lock_for_update
from ai_almanac.server.services import (
    benchmark_coverage,
    blend_units,
    boundaries,
    day_level_blends,
    guardrails,
    ledger,
    scoring_region,
    seasons,
    trajectory_sets,
)
from ai_almanac.server.services import coverage as data_coverage
from ai_almanac.server.services import data_sources as data_source_service
from ai_almanac.server.services.data_paths import GLOB_CHARACTERS, is_cloud_uri
from ai_almanac.server.services.events import audit, usage
from ai_almanac.server.services.execution import (
    ExecutionRequest,
    ResourceRequest,
    RunnerHandle,
)
from ai_almanac.server.services.focus_area import (
    FocusArea,
    area_bounds,
    area_label,
    country_of,
    parse_focus_area,
)
from ai_almanac.server.services.forecast_models import (
    archive_grid_step,
    linked_forecast_model_id,
    live_forecast_compatibility,
    parse_init_source,
)
from ai_almanac.server.services.forecast_pipeline import (
    CANONICAL_LEAD_DAY,
    ROLLOUT_MM_PER_UNIT,
    ArchiveLayout,
    Bounds,
    Extent,
    ForecastModel,
    GlobalGrid,
    IssueDatesBeforeInitData,
    ModelRun,
    PlanError,
    SeasonPlan,
    UnsupportedInitSource,
    plan_season,
    refuse_unsupported_init_source,
)
from ai_almanac.server.services.job_manager import ACTIVE_STATUSES
from ai_almanac.server.services.modal_runner import BLEND_INPUT_PREFIXES
from ai_almanac.server.services.onset_rules import (
    DEFAULT_ONSET_RULE,
    onset_fit_errors,
    onset_rule_errors,
)
from ai_almanac.server.services.registry import CatalogSnapshot, load_catalog
from ai_almanac.server.services.romp import (
    DEFAULT_MAX_FORECAST_DAY,
    DataPath,
    FilePattern,
    InitDays,
    Latitude,
    Longitude,
    Members,
    RompName,
    Year,
    default_lead_schedule,
    parse_model_dims,
    romp_safe_model_name,
    year_file_name,
)
from ai_almanac.server.services.runner_registry import get_job_runner
from ai_almanac.server.services.seasons import (
    SeasonState,
    SeasonWindow,
    resolve_season,
)
from ai_almanac.server.services.storage import get_storage
from ai_almanac.server.tables import jobs, users
from ai_almanac.settings import (
    blend_model_key,
    forecast_model_by_id,
    forecast_model_display_name,
    get_packaged_forecast_models,
    settings,
)


# Benchmark settings, parsed into the only value shapes ROMP accepts.
# model_dump(mode="json") gives the canonical form stored with the job and
# handed to the ROMP runners.
class RompParams(BaseModel):
    obs: RompName | None = None
    obs_file_pattern: FilePattern | None = None
    obs_var: RompName | None = None
    model_var: RompName | None = None
    file_pattern: FilePattern | None = None
    region: RompName | None = None
    event_type: RompName | None = None
    wet_threshold: FiniteFloat | None = None
    wet_init: FiniteFloat | None = None
    wet_spell: int | None = None
    dry_spell: int | None = None
    dry_extent: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    start_year_clim: Year | None = None
    end_year_clim: Year | None = None
    date_filter_year: Year | None = None
    max_forecast_day: int | None = None
    probabilistic: bool | None = None
    members: Members | None = None
    parallel: bool | None = None
    ref_model: RompName | None = None
    init_days: InitDays | None = None
    lat_min: Latitude | None = None
    lat_max: Latitude | None = None
    lon_min: Longitude | None = None
    lon_max: Longitude | None = None
    land_only: bool | None = None
    shp_only: bool | None = None
    nc_mask: DataPath | None = None
    focus_area: FocusArea | None = None
    ref_model_dir: DataPath | None = None
    ref_model_source_id: str | None = None
    thresh_file: DataPath | None = None
    thresh_var: RompName | None = None
    onset_rule: str | None = None
    onset_rule_params: dict[str, Any] | None = None
    onset_percentage_threshold: Annotated[FiniteFloat, Field(gt=0.0, le=1.0)] | None = None
    verification_window_list: list[tuple[int, int]] | None = None
    tolerance_days_list: list[int] | None = None
    day_bins: list[tuple[int, int]] | None = None
    mok: str | None = None
    fallback_date: str | None = None

    @model_validator(mode="after")
    def _validate_romp_invariants(self) -> Self:
        errors: list[str] = []

        if self.ref_model_source_id and self.ref_model_dir:
            errors.append("Specify either ref_model_source_id or ref_model_dir, not both")

        for label, value in (("mok", self.mok), ("fallback_date", self.fallback_date)):
            if value is not None and (err := _month_day_error(label, value)):
                errors.append(err)

        flat_legacy = {
            key: getattr(self, key)
            for key in ("wet_init", "wet_spell", "dry_spell", "dry_extent")
            if getattr(self, key) is not None
        }
        if self.onset_rule or self.onset_rule_params or flat_legacy:
            errors.extend(
                onset_rule_errors(
                    self.onset_rule or DEFAULT_ONSET_RULE,
                    self.onset_rule_params or {},
                    settings=flat_legacy,
                )
            )

        if self.max_forecast_day is not None and self.max_forecast_day < 15:
            errors.append(f"max_forecast_day must be at least 15, got {self.max_forecast_day}")
        effective_max_day = (
            self.max_forecast_day if self.max_forecast_day is not None else DEFAULT_MAX_FORECAST_DAY
        )

        if self.verification_window_list is not None:
            if not self.verification_window_list:
                errors.append("verification_window_list must contain at least one window")
            if len(set(self.verification_window_list)) != len(self.verification_window_list):
                errors.append("verification_window_list must not contain duplicate windows")
            for start, end in self.verification_window_list:
                if not (1 <= start < end <= effective_max_day):
                    errors.append(
                        f"verification_window ({start}, {end}) must satisfy "
                        f"1 <= start < end <= {effective_max_day}"
                    )

        if self.tolerance_days_list is not None:
            if any(isinstance(t, bool) or t < 0 for t in self.tolerance_days_list):
                errors.append("tolerance_days_list entries must be non-negative integers")
            expected_windows = (
                len(self.verification_window_list)
                if self.verification_window_list is not None
                else (
                    len(default_lead_schedule(effective_max_day)[0])
                    if effective_max_day >= 15
                    else None
                )
            )
            if expected_windows is not None and len(self.tolerance_days_list) != expected_windows:
                errors.append(
                    f"tolerance_days_list length ({len(self.tolerance_days_list)}) must match "
                    f"verification_window_list length ({expected_windows})"
                )

        if self.day_bins is not None:
            if not self.day_bins:
                errors.append("day_bins must contain at least one bin")
            for start, end in self.day_bins:
                if not (1 <= start < end <= effective_max_day):
                    errors.append(
                        f"day_bins entry ({start}, {end}) must satisfy "
                        f"1 <= start < end <= {effective_max_day}"
                    )
            for (_, prev_end), (next_start, _) in zip(
                self.day_bins, self.day_bins[1:], strict=False
            ):
                if next_start <= prev_end:
                    errors.append("day_bins must be strictly sorted and non-overlapping")
                    break
            if (
                self.probabilistic
                and self.verification_window_list
                and self.day_bins
                and max(end for _, end in self.day_bins)
                > max(end for _, end in self.verification_window_list)
            ):
                errors.append(
                    "day_bins maximum end day must not exceed the last verification window end day"
                )

        if (
            self.verification_window_list is not None or self.day_bins is not None
        ) and effective_max_day >= 15:
            default_windows, _, default_bins = default_lead_schedule(effective_max_day)
            effective_windows = (
                self.verification_window_list
                if self.verification_window_list is not None
                else list(default_windows)
            )
            effective_bins = self.day_bins if self.day_bins is not None else list(default_bins)
            if effective_windows and effective_bins:
                for w_start, w_end in effective_windows:
                    if not any(
                        w_start <= b_start and b_end <= w_end for b_start, b_end in effective_bins
                    ):
                        errors.append(
                            f"verification_window ({w_start}, {w_end}) contains no day_bins entry"
                        )
                for b_start, b_end in effective_bins:
                    if not any(
                        w_start <= b_start and b_end <= w_end
                        for w_start, w_end in effective_windows
                    ):
                        errors.append(
                            f"day_bins entry ({b_start}, {b_end}) does not lie inside any "
                            "verification window"
                        )

        if errors:
            raise ValueError("; ".join(errors))
        return self


class ResolvedRompParams(RompParams):
    """Settings after submission resolves them, including the years ROMP evaluates."""

    years: tuple[Year, ...] | None = None
    years_clim: tuple[Year, ...] | None = None


class JobCreate(BaseModel):
    dataset_id: str
    model_name: str
    params: RompParams = RompParams()
    run_id: str | None = None


class JobOut(BaseModel):
    id: str
    job_type: str = "benchmark"
    dataset_id: str
    status: str
    model_name: str
    model_display_name: str
    model_source_id: str | None = None
    model_dir: str | None = None
    obs_dir: str | None = None
    params: dict | None = None
    blend_name: str | None = None
    model_source_ids: list[str] | None = None
    blend_params: dict | None = None
    blend_id: str | None = None
    forecast_model_ids: list[str] | None = None
    init_source: str | None = None
    season_year: int | None = None
    region_id: str | None = None
    region_name: str | None = None
    romp_region: str | None = None
    created_at: str
    started_at: str | None
    completed_at: str | None
    error: str | None
    is_owner: bool = True
    visibility: str = "private"
    run_id: str | None = None


def job_region_metadata(cfg: dict, catalog: CatalogSnapshot) -> dict[str, str | None]:
    # A run scored by place has a name and no catalogue region.
    if cfg.get("region_name"):
        return {
            "region_id": cfg.get("region_id"),
            "region_name": cfg["region_name"],
            "romp_region": cfg.get("romp_region") or (cfg.get("romp_params") or {}).get("region"),
        }

    region = catalog.region(cfg.get("region_id"))
    if region is None:
        dataset_config = cfg.get("dataset_config") or {}
        region = catalog.region(dataset_config.get("region"))
    if region is None:
        region = catalog.region_by_romp_name((cfg.get("romp_params") or {}).get("region"))

    if region:
        return {
            "region_id": region["id"],
            "region_name": region["display_name"],
            "romp_region": region.get("romp_name") or "custom",
        }

    romp_region = (cfg.get("romp_params") or {}).get("region")
    return {
        "region_id": None,
        "region_name": romp_region,
        "romp_region": romp_region,
    }


def row_to_job_out(row: dict, current_user_id: str | None, catalog: CatalogSnapshot) -> JobOut:
    cfg = json.loads(row.get("config_json") or "{}")
    model_config = cfg.get("model_config") or {}
    model_name = cfg.get("model_name", "")
    is_owner = (current_user_id is None) or (row.get("user_id") == current_user_id)
    region_metadata = job_region_metadata(cfg, catalog)
    job_type = row.get("job_type") or cfg.get("job_type") or "benchmark"
    source_ids = cfg.get("model_source_ids")
    forecast_models = cfg.get("forecast_model_ids")
    return JobOut(
        id=row["id"],
        job_type=str(job_type),
        dataset_id=row["dataset_id"],
        status=row["status"],
        model_name=model_name,
        model_display_name=cfg.get("model_display_name")
        or model_config.get("display_name")
        or model_name,
        model_source_id=cfg.get("model_source_id") or model_config.get("id"),
        model_dir=cfg.get("model_dir") if job_type == "benchmark" else None,
        obs_dir=cfg.get("obs_dir") if job_type == "benchmark" else None,
        params=cfg.get("romp_params") or None,
        blend_name=cfg.get("blend_name") or cfg.get("name"),
        model_source_ids=list(source_ids) if isinstance(source_ids, list) else None,
        blend_params=cfg.get("blend_params") or None,
        blend_id=cfg.get("blend_id"),
        forecast_model_ids=list(forecast_models) if isinstance(forecast_models, list) else None,
        init_source=cfg.get("init_source"),
        season_year=cfg.get("season_year") if isinstance(cfg.get("season_year"), int) else None,
        **region_metadata,
        created_at=row["created_at"],
        started_at=row.get("started_at"),
        completed_at=row.get("completed_at"),
        error=row.get("error"),
        is_owner=is_owner,
        visibility=row.get("visibility") or "private",
        run_id=row.get("run_id"),
    )


def apply_region_params(romp_params: dict, catalog: CatalogSnapshot) -> dict:
    params = dict(romp_params)
    region_id = params.pop("region", None)
    if not region_id:
        return params

    region_def = catalog.region(region_id)
    if not region_def:
        params["region"] = region_id
        return params

    if region_def.get("romp_name"):
        params["region"] = region_def["romp_name"]
        return params

    params["region"] = "custom"
    if region_def["id"] == "custom":
        params.setdefault("land_only", False)
        params.setdefault("shp_only", False)
        return params
    for key in ("lat_min", "lat_max", "lon_min", "lon_max"):
        params.setdefault(key, region_def[key])
    params.setdefault("land_only", region_def.get("land_only", False))
    params.setdefault("shp_only", region_def.get("shp_only", False))
    return params


def apply_inferred_custom_bounds(
    params: dict,
    observation_metadata: dict,
    model_metadata: dict,
) -> dict:
    if params.get("region") != "custom":
        return params

    observation_bounds = observation_metadata.get("spatial_bounds")
    model_bounds = model_metadata.get("spatial_bounds")
    if not isinstance(observation_bounds, dict) or not isinstance(model_bounds, dict):
        raise HTTPException(
            status_code=409,
            detail="Custom coverage requires inferred spatial bounds for both data sources.",
        )

    # The same comparison that paired the sources, so the two never disagree.
    overlap = data_coverage.overlap(observation_bounds, model_bounds)
    if overlap is None:
        raise HTTPException(
            status_code=400,
            detail="The selected observation and forecast sources do not overlap geographically.",
        )

    bounded = dict(params)
    for key, value in overlap.items():
        bounded.setdefault(key, value)
    bounded.setdefault("land_only", False)
    bounded.setdefault("shp_only", False)
    return bounded


def _not_ready_detail(source: dict, user_id: str, fallback: str) -> str:
    """Why a source isn't ready, for the caller allowed to know.

    A registration failure names the source's backing path (see
    ``data_sources._inspect_gcs_source``), so shared and built-in sources report
    only that they aren't ready. Their owner, and an admin reading the source
    directly, still get the real reason.
    """
    if source.get("owner_id") == user_id:
        return source.get("validation_error") or fallback
    return fallback


def _readable_path(source: dict, user_id: str) -> str:
    """The canonical location a run reads `source` from, checked again at submission.

    Only the owner sees why a source can't be read; the reason may name its path.
    """
    try:
        return data_source_service.readable_location(source).uri
    except data_source_service.UnreadableFiles as exc:
        detail = (
            str(exc)
            if source.get("owner_id") == user_id
            else f"Data source {source['name']!r} cannot be read"
        )
        raise HTTPException(status_code=409, detail=detail) from exc


async def _resolve_obs_dir(dataset_id: str, user_id: str) -> str | None:
    """Resolve an observation source to the path a runner reads."""
    source = await data_source_service.get_source(dataset_id)
    if not source:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if source["kind"] != "obs":
        raise HTTPException(status_code=400, detail="Selected source is not observations")
    # Same owner-or-shared rule _resolve_model_source applies: a source id is not
    # a capability, and the errors below disclose the source's name and coverage.
    if not data_source_service.visible_to(source, user_id):
        raise HTTPException(status_code=404, detail="Dataset not found")
    if source.get("status") != "ready":
        raise HTTPException(
            status_code=409,
            detail=_not_ready_detail(source, user_id, "Observation source is not ready"),
        )
    return _readable_path(source, user_id)


# Workflow defaults the blend uses when a field is unset: the platform's season
# defaults, which mirror build_intermediates' defaults in modal/blending_app.py.
DEFAULT_CUTOFF_MONTH_DAY = seasons.DEFAULT_SEASON_START
DEFAULT_THRESHOLD_MM = 20.0
DEFAULT_REF_ONSET_MONTH_DAY = "06-01"


def _month_day_error(label: str, value: str) -> str | None:
    """Reject anything but a zero-padded ``MM-DD`` that exists in every year.

    Feb 29 is refused: the workflow builds a date from it for each season, which
    fails in non-leap years.
    """
    try:
        valid = re.fullmatch(r"\d{2}-\d{2}", value) and datetime.strptime(
            f"2001-{value}", "%Y-%m-%d"
        )
    except ValueError:
        valid = False
    if not valid:
        return (
            f"{label} must be a calendar date in MM-DD form (e.g. 05-01, not Feb 29), got {value!r}"
        )
    return None


def blend_dates(
    first_issue: str | None, last_issue: str | None, earliest_onset: str | None
) -> dict[str, str]:
    first = first_issue or DEFAULT_CUTOFF_MONTH_DAY
    onset = earliest_onset or max(first, DEFAULT_REF_ONSET_MONTH_DAY)
    return {
        "cutoff_month_day": first,
        "issue_end_month_day": last_issue or seasons.DEFAULT_SEASON_END,
        "ref_onset_month_day": onset,
        # Older jobs lack this key and use the package's original June 2 member cutoff.
        "fixed_cutoff_month_day": onset,
    }


class BlendCalendar(BaseModel):
    first_issue: str
    last_issue: str
    earliest_onset: str
    member_onset: str | None


def stored_blend_calendar(params: dict | None) -> BlendCalendar | None:
    if not params:
        return None
    dates = blend_dates(
        params.get("cutoff_month_day"),
        params.get("issue_end_month_day"),
        params.get("ref_onset_month_day") or params.get("mok_month_day"),
    )
    return BlendCalendar(
        first_issue=dates["cutoff_month_day"],
        last_issue=dates["issue_end_month_day"],
        earliest_onset=dates["ref_onset_month_day"],
        member_onset=params.get("fixed_cutoff_month_day"),
    )


def onset_param_errors(
    threshold_mm: float | None,
    cutoff_month_day: str | None,
    ref_onset_month_day: str | None,
    issue_end_month_day: str | None = None,
) -> list[str]:
    """Check the same dates for setup, assistant requests and submission."""
    errors: list[str] = []
    if threshold_mm is not None and not (math.isfinite(threshold_mm) and threshold_mm > 0):
        errors.append(f"Onset rainfall threshold must be positive, got {threshold_mm}")
    for label, value in (
        ("First issue date", cutoff_month_day),
        ("Last issue date", issue_end_month_day),
        ("Earliest onset date", ref_onset_month_day),
    ):
        if value is not None:
            err = _month_day_error(label, value)
            if err:
                errors.append(err)
    if errors:
        return errors
    dates = blend_dates(cutoff_month_day, issue_end_month_day, ref_onset_month_day)
    first = dates["cutoff_month_day"]
    if dates["issue_end_month_day"] == first:
        errors.append("The last issue date must be later than the first issue date.")
    elif dates["issue_end_month_day"] < first:
        errors.append(
            f"Last issue date {dates['issue_end_month_day']} is before the first issue date "
            f"{first}. Choose dates within one calendar year."
        )
    if dates["ref_onset_month_day"] < first:
        errors.append(
            f"Earliest onset date {ref_onset_month_day} is before the first issue date {first}."
        )
    return errors


class DayLevelSettings(BaseModel):
    """How the day-level blend is cross-validated and how its forest grows.

    Every setting is optional and forwarded only when given, so an unset one
    keeps the day-level run's default: one CV year out per fold, and
    onset_forest.ForestParams' own forest settings. Holding several CV years
    out per fold cuts the forests fitted (and run time) by that factor, at the
    cost of training on fewer years per fold; the week-level blend still
    leaves one year out at a time.
    """

    model_config = ConfigDict(extra="forbid")

    years_per_fold: int | None = Field(
        default=None,
        ge=1,
        le=10,
        description="CV holdout years held out together per day-level fold, in "
        "contiguous blocks; 1 (the default) leaves one year out at a time.",
    )
    trees: int | None = Field(default=None, ge=10, le=500, description="Trees in the forest.")
    max_depth: int | None = Field(
        default=None, ge=1, le=64, description="Deepest a tree may grow; unset for no limit."
    )
    min_samples_leaf: int | None = Field(
        default=None, ge=1, le=1000, description="Fewest training rows a leaf may hold."
    )
    max_samples: float | None = Field(
        default=None,
        gt=0.0,
        le=1.0,
        description="Share of the training rows each tree's bootstrap sample draws.",
    )


class BlendParams(BaseModel):
    """Blend preparation and training hyperparameters."""

    forecast_years: str | None = None
    obs_years: str | None = None
    training_years: str
    cv_holdout_years: str
    true_holdout_years: str | None = None
    formula_text: str | None = None
    threshold_mm: float | None = Field(
        default=None,
        description="Rainfall accumulation (mm) over the onset window that triggers onset.",
    )
    cutoff_month_day: str | None = Field(
        default=None,
        description="First forecast issue date (MM-DD). Defaults to 05-01.",
    )
    issue_end_month_day: str | None = Field(
        default=None,
        description="Last forecast issue date (MM-DD). Defaults to 07-31.",
    )
    ref_onset_month_day: str | None = Field(
        default=None,
        description="Earliest eligible onset for observations and models (MM-DD). "
        "Defaults to June 1 or the first issue, whichever is later.",
    )
    focus_area: FocusArea | None = None
    # Omitted, the day-level blend trains with DayLevelSettings' defaults.
    day_level: DayLevelSettings | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_mok_month_day(cls, data: object) -> object:
        # onset_blending renamed "MOK date" to "reference onset"; keep the old
        # request key working and normalize stored/echoed params to the new one.
        if isinstance(data, dict) and "mok_month_day" in data:
            data = dict(data)
            legacy = data.pop("mok_month_day")
            if data.get("ref_onset_month_day") is None and legacy is not None:
                data["ref_onset_month_day"] = legacy
        return data

    @model_validator(mode="after")
    def _check_onset_params(self) -> BlendParams:
        errors = onset_param_errors(
            self.threshold_mm,
            self.cutoff_month_day,
            self.ref_onset_month_day,
            self.issue_end_month_day,
        )
        if errors:
            raise ValueError("; ".join(errors))
        return self


class BlendCreate(BaseModel):
    name: str
    obs_dataset_id: str
    model_ids: list[str]
    params: BlendParams
    run_id: str | None = None
    # None follows the deployment's enable_day_level_blend; see trains_day_level_blend.
    train_day_level_blend: bool | None = None


def day_level_blend_error(requested: bool | None) -> str | None:
    if requested and not settings.enable_day_level_blend:
        return (
            "Day-level onset probabilities are turned off on this deployment; "
            "leave train_day_level_blend unset."
        )
    return None


def trains_day_level_blend(requested: bool | None) -> bool:
    """A blend trains day-level probabilities where the deployment allows, unless it opts out."""
    return settings.enable_day_level_blend and requested is not False


class BlendOut(BaseModel):
    id: str
    name: str
    status: str
    model_names: list[str]
    region_id: str | None = None
    created_at: str
    completed_at: str | None = None
    error: str | None = None
    is_owner: bool = True
    visibility: str = "private"
    run_id: str | None = None
    # Accepted-but-limited notes recorded at submission (e.g. a member that can
    # never run a live forecast). Frozen with the job so the limitation stays
    # attached to the result it applies to.
    warnings: list[str] = []
    # Member name → live forecast model id, for members whose archive is linked.
    forecast_models: dict[str, str] = {}
    # Years kept out of every fit, so results can show their scores apart.
    true_holdout_years: list[int] = []
    # The day-level blend, when it trains in its own run alongside this one:
    # "running" (the blend can be complete while it still trains), then
    # "complete", "failed", or "canceled". None when it trains with the blend
    # or not at all.
    day_level_status: str | None = None
    day_level_error: str | None = None


_blend_model_key = blend_model_key

# The onset climatology needs this many observation years before the first
# forecast year to be estimable. Owned by ``services.guardrails`` alongside the
# other statistical thresholds; also mirrored by ``min_onset_years`` in
# modal/blending_app.py and ``MIN_ONSET_YEARS`` in
# web/src/routes/blends/year-coverage.ts.
MIN_ONSET_YEARS = guardrails.DEFAULT_GUARDRAILS.min_onset_years

# A data source's registered ``(start_year, end_year)``, either side unknown.
YearRange = tuple[int | None, int | None]


def _registered_year(value: object) -> int | None:
    """A registered year, or None when it isn't one.

    Source metadata is a free-form caller-supplied dict, so a year can be a
    string or anything else. Parse it here rather than letting a non-integer
    reach the coverage arithmetic as a 500.
    """
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def source_year_range(source: dict | None) -> YearRange:
    metadata = (source or {}).get("metadata") or {}
    return _registered_year(metadata.get("start_year")), _registered_year(metadata.get("end_year"))


def source_missing_years(metadata: dict | None) -> set[int]:
    """Years missing inside a source's registered range. Sources registered
    before gaps were detected have none recorded: unknown, treated as gap-free."""
    value = (metadata or {}).get("missing_years")
    if not isinstance(value, list):
        return set()
    return {year for item in value if (year := _registered_year(item)) is not None}


def _years_between(first: int, last: int, missing: set[int]) -> list[int]:
    return [year for year in range(first, last + 1) if year not in missing]


def skip_missing_years(romp_params: dict, obs_missing: set[int], model_missing: set[int]) -> dict:
    """ROMP params with explicit year lists that leave out years with no data.

    ROMP reads one ``{year}.nc`` per evaluation year (observations and model)
    and per climatology year (observations only), so a gap year inside the
    range fails the run. Unset lists make ROMP use the full range. Raises
    ValueError when a gap swallows every year.
    """
    start_date, end_date = romp_params.get("start_date"), romp_params.get("end_date")
    if not start_date or not end_date:
        return romp_params
    start, end = int(str(start_date)[:4]), int(str(end_date)[:4])
    years = _years_between(start, end, obs_missing | model_missing)
    years_clim = _years_between(
        int(romp_params.get("start_year_clim") or start),
        int(romp_params.get("end_year_clim") or end),
        obs_missing,
    )
    if not years:
        raise ValueError(f"The chosen sources have no data for any year in {start}-{end}.")
    if not years_clim:
        raise ValueError("The observations have no data for any climatology year.")
    return {**romp_params, "years": years, "years_clim": years_clim}


def missing_years_warning(source_name: str, years: Iterable[int]) -> str:
    listed = ", ".join(map(str, sorted(years)))
    return f"{source_name} has no data for {listed}; the benchmark skips those years."


def blend_year_coverage(
    obs_years: YearRange,
    model_years: list[YearRange],
    missing_years: Iterable[int] = (),
) -> dict | None:
    """Years the observations and every forecast model share, plus the earliest
    forecast year whose onset climatology has enough observations behind it,
    and the years inside that range some source has no data for.

    None when any source's range is unregistered: the rule is then unenforceable
    rather than violated. Mirrored by web/src/routes/blends/year-coverage.ts.
    """
    obs_start, obs_end = obs_years
    if obs_start is None or obs_end is None or not model_years:
        return None
    model_starts = [start for start, _ in model_years]
    model_ends = [end for _, end in model_years]
    if any(y is None for y in model_starts) or any(y is None for y in model_ends):
        return None
    return {
        "start": max(obs_start, *model_starts),
        "end": min(obs_end, *model_ends),
        "earliest_forecast": max(obs_start + MIN_ONSET_YEARS, *model_starts),
        "missing": sorted(set(missing_years)),
    }


def blend_coverage_errors(forecast_years: list[int], coverage: dict | None) -> list[str]:
    """Coverage-rule violations for a blend's forecast years.

    Shared by every entry point — direct submission (``create_blend_for_user``)
    and the chat validation path (``blend_domain._year_errors``) — so a config
    the UI rejects cannot slip in through the API.

    This guards the caller against their own under-determined climatology; it is
    not a security boundary. A caller who registers a source with no year
    metadata (or invents a wide range) makes ``coverage`` None and the rule
    unenforceable, which costs them result quality and compute, nobody else.
    """
    if coverage is None or not forecast_years:
        return []
    errors: list[str] = []
    low, high = min(forecast_years), max(forecast_years)
    if low < coverage["start"] or high > coverage["end"]:
        errors.append(f"Chosen sources only share data for {coverage['start']}-{coverage['end']}.")
    if low < coverage["earliest_forecast"]:
        errors.append(
            f"Climatology needs {MIN_ONSET_YEARS} years of observations before the "
            f"first forecast year — start at {coverage['earliest_forecast']} or later."
        )
    gaps = sorted(set(forecast_years) & set(coverage.get("missing", ())))
    if gaps:
        errors.append(
            f"Some chosen sources have no data for {', '.join(map(str, gaps))} — "
            "leave those years out."
        )
    return errors


def _year_span(years: list[int]) -> str:
    return str(years[0]) if years[0] == years[-1] else f"{years[0]}-{years[-1]}"


def blend_split_errors(
    forecast_years: list[int],
    training: list[int],
    cv_holdout: list[int],
    true_holdout: list[int],
) -> list[str]:
    """Split years with no forecast data staged for them.

    The blend trains and validates only on rows with forecast data, so a
    training/holdout year outside ``forecast_years`` contributes zero rows —
    an all-outside split reaches the final fit with an empty training set and
    crashes it. Trivially satisfied when ``forecast_years`` defaults to the
    union of the splits; only an explicit ``forecast_years`` can violate it.
    Mirrored by web/src/routes/blends/year-coverage.ts.
    """
    staged = set(forecast_years)
    errors: list[str] = []
    for label, years in (
        ("Training", training),
        ("CV holdout", cv_holdout),
        ("True holdout", true_holdout),
    ):
        missing = sorted(set(years) - staged)
        if missing:
            errors.append(
                f"{label} years {_year_span(missing)} have no forecast data — "
                f"forecast years cover {_year_span(sorted(staged))}."
            )
    return errors


class BlendMember(NamedTuple):
    """A blend member as the live-forecast checks see it."""

    name: str
    forecast_model_id: str | None
    archive_step: float | None


def blend_member(name: str, source: dict) -> BlendMember:
    return BlendMember(name, linked_forecast_model_id(source), archive_grid_step(source))


def live_forecast_blockers(members: Iterable[BlendMember]) -> list[str]:
    """Why each blocked member keeps the blend from running as a live forecast.

    Live scoring needs a rolled-out season for *every* member of the blend, so a
    single blocked member (no linked live model, or one on a different grid than
    the archive) makes the whole blend history-only. An unknown archive grid
    step falls back to the registry-only check.
    """
    registry = get_packaged_forecast_models()
    blockers = []
    for member in members:
        verdict = live_forecast_compatibility(
            member.forecast_model_id, member.archive_step, registry
        )
        if verdict.status != "ready":
            blockers.append(f"{member.name}: {verdict.detail}")
    return sorted(blockers)


def blend_forecast_models(cfg: dict, sources_by_id: Mapping[str, dict]) -> dict[str, str]:
    """Live forecast model id for each blend member whose archive links to one.

    Read from the member's data source rather than frozen into the blend, so
    linking an archive after training makes its existing blends forecastable.
    """
    linked = {}
    for name, source_id in zip(
        cfg.get("model_names") or [], cfg.get("model_source_ids") or [], strict=False
    ):
        model_id = linked_forecast_model_id(sources_by_id.get(source_id) or {})
        if model_id is not None:
            linked[name] = model_id
    return linked


def historical_only_warning(members: Iterable[BlendMember]) -> list[str]:
    """Warn, at blend submission, that a blend can never run a live forecast.

    History-only blends are a legitimate research result, so this does not block
    submission — but the limitation belongs at submission time, before training
    is paid for, rather than surfacing as a rejection at forecast time.
    """
    blockers = live_forecast_blockers(members)
    if not blockers:
        return []
    return [
        "This blend cannot be run as a live forecast. "
        + " ".join(blockers)
        + " It can still be trained and scored on past seasons."
    ]


def grid_mismatch_errors(
    obs_step: float | None, members: Iterable[tuple[str, float | None]]
) -> list[str]:
    """Reject models whose registered grid differs from the observations'.

    Scoring pairs observation and forecast cells by array position, not by
    coordinate, so mismatched grids score the wrong cells (or none) instead of
    failing loudly. Members are (name, grid step) pairs; a source registered
    before grid steps were recorded has no step and is not checked.
    """
    if obs_step is None:
        return []
    mismatched = [
        f"{name} is on a {step:g}° grid"
        for name, step in members
        if step is not None and not math.isclose(step, obs_step)
    ]
    if not mismatched:
        return []
    return [
        f"The observations are on a {obs_step:g}° grid, but "
        + "; ".join(sorted(mismatched))
        + ". Choose observations and models on the same grid."
    ]


def blend_model_layout(metadata: dict) -> dict:
    """A source's registered dim names and unit conversion, for the blend runner."""
    return {
        "forecast_dims": parse_model_dims(metadata.get("forecast_dims")),
        "unit_cvt": float(metadata.get("unit_cvt") or 1.0),
    }


def blend_layout_errors(layouts: Iterable[tuple[str, dict]]) -> list[str]:
    """Reject sources whose start-date dim blending cannot decode.

    The blending reader decodes forecast start dates only from a dim literally
    named "time"; any other name would be read as raw numbers, not dates.
    """
    renamed = [
        f"{name} names it {dims['init_time']!r}"
        for name, layout in layouts
        if (dims := layout["forecast_dims"]) and dims.get("init_time", "time") != "time"
    ]
    if not renamed:
        return []
    return [
        "Blending reads the forecast start date from a dimension named 'time', but "
        + "; ".join(sorted(renamed))
        + "."
    ]


def _file_pattern(source: Mapping) -> str:
    return data_source_service.source_file_pattern(source["kind"], source.get("metadata") or {})


def blend_pattern_error(source: Mapping) -> str | None:
    """Why a blend can't pick `source`'s files out by its file pattern; None when it can."""
    pattern = _file_pattern(source)
    if source["kind"] == "model" and (pattern.count("{}") != 1 or GLOB_CHARACTERS & set(pattern)):
        return (
            f"Blends read one file per year, so {source['name']!r} needs a file pattern "
            f"with a single '{{}}' for the year and no wildcards; it has {pattern!r}."
        )
    if GLOB_CHARACTERS & set(pattern.rpartition("/")[0]):
        return (
            f"Blends read files from one folder, so {source['name']!r} needs a file pattern "
            f"without wildcards in its folders; it has {pattern!r}."
        )
    return None


def year_files(source: Mapping, years: Iterable[int]) -> list[str]:
    """The model's file for each year, at its own location (a local folder, ``gs://`` or ``s3://``).

    The unit of staging is one file per year, so a job pulls exactly the years
    it uses instead of a whole (potentially GB-scale) folder. The source's pattern
    has passed `blend_pattern_error`.
    """
    base = str(source["path"]).rstrip("/")
    return [f"{base}/{year_file_name(_file_pattern(source), year)}" for year in years]


# Reanalysis starts in the 1940s and no forecast is staged beyond the next
# century; the bound exists so a range spec expands to a list, not a heap.
_EARLIEST_YEAR, _LATEST_YEAR = 1800, 2200


def _calendar_year(text: str) -> int:
    year = int(text)
    if not _EARLIEST_YEAR <= year <= _LATEST_YEAR:
        raise ValueError(f"year out of range: {year}")
    return year


def _parse_year_spec(value: str | None) -> list[int]:
    """Parse a year spec ('2019:2024', '2021,2022') into sorted unique years.

    Mirrors the Modal app's ``_parse_years`` so the staging years computed here
    match what the training step expects. Raises ValueError on a malformed token.
    """
    if not value:
        return []
    years: list[int] = []
    for part in value.split(","):
        token = part.strip()
        if not token:
            continue
        if ":" in token:
            start_text, end_text = token.split(":", 1)
            years.extend(range(_calendar_year(start_text), _calendar_year(end_text) + 1))
        else:
            years.append(_calendar_year(token))
    return sorted(dict.fromkeys(years))


def _blend_forecast_years(params: BlendParams) -> list[int]:
    """Years to stage per forecast model: explicit ``forecast_years`` if given,
    else the union of the training / CV / true-holdout years.

    Resolved on the server so each forecast model stages exactly these years
    (one ``{year}.nc`` file each) instead of a whole multi-GB dataset dir, and so
    ``run_blend`` receives concrete file URIs rather than scanning a prefix.
    """
    explicit = _parse_year_spec(params.forecast_years)
    if explicit:
        return explicit
    return _parse_year_spec(
        ",".join(
            spec
            for spec in (
                params.training_years,
                params.cv_holdout_years,
                params.true_holdout_years,
            )
            if spec
        )
    )


def years_or_empty(value: str | None) -> list[int]:
    """A stored or submitted year spec, with a malformed one read as no years."""
    try:
        return _parse_year_spec(value)
    except ValueError:
        return []


def blend_years(params: BlendParams) -> guardrails.BlendYears:
    """A blend's three year sets parsed for the guardrail predicates.

    Tolerant of malformed specs on purpose: a bad token is already reported as
    "Invalid year specification" by ``_blend_forecast_years`` before this is
    reached, and treating an unparseable spec as empty here keeps the guardrails
    from turning one syntax error into a second, more confusing complaint.
    """

    return guardrails.BlendYears(
        training=years_or_empty(params.training_years),
        cv_holdout=years_or_empty(params.cv_holdout_years),
        true_holdout=years_or_empty(params.true_holdout_years),
    )


def blend_row_to_out(
    row: dict, current_user_id: str | None, sources_by_id: Mapping[str, dict] | None = None
) -> BlendOut:
    cfg = json.loads(row.get("config_json") or "{}")
    is_owner = (current_user_id is None) or (row.get("user_id") == current_user_id)
    return BlendOut(
        id=row["id"],
        name=cfg.get("blend_name") or "",
        status=row["status"],
        model_names=cfg.get("model_names") or [],
        region_id=cfg.get("region_id"),
        created_at=row["created_at"],
        completed_at=row.get("completed_at"),
        error=row.get("error"),
        is_owner=is_owner,
        visibility=row.get("visibility") or "private",
        run_id=row.get("run_id"),
        warnings=cfg.get("warnings") or [],
        forecast_models=blend_forecast_models(cfg, sources_by_id or {}),
        true_holdout_years=years_or_empty(
            (cfg.get("blend_params") or {}).get("true_holdout_years")
        ),
        day_level_status=row.get("day_level_status"),
        day_level_error=row.get("day_level_error"),
    )


async def _resolve_model_source(model_id: str, user_id: str) -> dict:
    return _checked_model_source(await data_source_service.get_source(model_id), model_id, user_id)


def _checked_model_source(source: dict | None, model_id: str, user_id: str) -> dict:
    if not source or source["kind"] != "model":
        raise HTTPException(status_code=400, detail=f"Unknown model: {model_id!r}")
    if not data_source_service.visible_to(source, user_id):
        raise HTTPException(status_code=404, detail=f"Model not found: {model_id!r}")
    if source.get("status") != "ready":
        raise HTTPException(
            status_code=409,
            detail=_not_ready_detail(
                source, user_id, f"Model source is not ready: {source['name']!r}"
            ),
        )
    return {**source, "path": _readable_path(source, user_id)}


async def _open_step(row: dict, attribution: ledger.Attribution) -> None:
    """Write the job's provenance step at submission, before it can run (D-R2)."""
    params = {"dataset_id": row["dataset_id"], **json.loads(row.get("config_json") or "{}")}
    await ledger.open_job_step(
        row["id"],
        row["job_type"],
        params,
        attribution,
    )


async def _record_submission(job_id: str, handle: RunnerHandle) -> None:
    """Persist the runner handle once submit returns.

    The local runner's supervisor advances status itself; a remote runner is
    already executing once spawned, so its job moves to running — but only from
    queued. A cancel that landed while submit was in flight must win, and the
    handle must still be stored so the reconciler can cancel the remote call.
    """
    values: dict = {"runner_handle": handle.as_dict()}
    if handle.runner != "local":
        values["status"] = sa.case((jobs.c.status == "queued", "running"), else_=jobs.c.status)
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == job_id).values(**values))


def blend_input_error(source: Mapping, *, on_modal: bool) -> str | None:
    """Why a blend can't read `source` where it runs; None when it can.

    A blend on this computer copies gs:// and s3:// files to disk first. On Modal,
    s3:// is still refused: the blending app deploys apart from this server and may
    be one release behind, and a stored blend config is reused by later forecasts,
    so s3:// inputs must not reach it until a release after the one that taught it
    to fetch them. In that next release, widen `BLEND_INPUT_PREFIXES` (and drop its tests).
    """
    if _modal_cannot_stage_for_blend(str(source.get("path") or ""), on_modal=on_modal):
        return (
            f"Blends can't read data kept in s3:// buckets yet, so {source['name']!r} "
            "can be benchmarked but not blended."
        )
    return None


def _modal_cannot_stage_for_blend(uri: str, *, on_modal: bool) -> bool:
    return on_modal and is_cloud_uri(uri) and not uri.startswith(BLEND_INPUT_PREFIXES)


def blend_source_error(source: Mapping, *, on_modal: bool) -> str | None:
    """Why a blend can't use `source`'s files where it runs; None when it can."""
    return blend_pattern_error(source) or blend_input_error(source, on_modal=on_modal)


def area_data_error(area: FocusArea | None, sources: Sequence[Mapping]) -> str | None:
    """Why the sources have no data in the area of interest; None when they may.

    Only extents are compared: an area inside a source's box but between its grid
    points, or over cells with no values, still gets through.
    """
    if area is None:
        return None
    box = area_bounds(area)
    if outside := data_coverage.missing_from(box, sources):
        names = ", ".join(source["name"] for source in outside)
        verb = "has" if len(outside) == 1 else "have"
        return (
            f"{names} {verb} no data in {area_label(area)}. "
            "Choose an area the observations and models cover."
        )
    extents = [data_coverage.bounds_of(source) for source in sources]
    if data_coverage.shared_within(box, extents) is None:
        return (
            f"The observations and models share no data in {area_label(area)}. "
            "Choose an area they all cover."
        )
    return None


async def create_blend_for_user(
    body: BlendCreate, user_id: str, *, attribution: ledger.Attribution
) -> BlendOut:
    """Submit a blend-training job: prepare intermediates and train weights."""
    if not body.model_ids:
        raise HTTPException(status_code=400, detail="At least one model is required")
    if day_level_error := day_level_blend_error(body.train_day_level_blend):
        raise HTTPException(status_code=400, detail=day_level_error)

    obs_dir = await _resolve_obs_dir(body.obs_dataset_id, user_id)
    obs_source = await data_source_service.get_source(body.obs_dataset_id)
    on_modal = get_job_runner().name == "modal"
    if blocked := blend_source_error(obs_source, on_modal=on_modal):
        raise HTTPException(status_code=422, detail=blocked)

    try:
        forecast_years = _blend_forecast_years(body.params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid year specification: {exc}") from exc
    if not forecast_years:
        raise HTTPException(
            status_code=400,
            detail="Blend requires training years or explicit forecast years",
        )

    model_names: list[str] = []
    # Per-model list of yearly files to stage — resolved here so the staging
    # year filter and file pattern live on the server, and run_blend just
    # downloads the files it is given.
    model_files: dict[str, list[str]] = {}
    # Per-model dim names and unit conversion from registration, so the blend
    # reads each archive as uploaded.
    model_layouts: dict[str, dict] = {}
    model_years: list[YearRange] = []
    # The blend keys everything on the slug; warnings read better with the name
    # the user picked the source by.
    model_sources: list[dict] = []
    for model_id in body.model_ids:
        source = await _resolve_model_source(model_id, user_id)
        key = _blend_model_key(source["name"])
        if key in model_files:
            raise HTTPException(
                status_code=400, detail=f"Duplicate model in blend: {source['name']!r}"
            )
        if blocked := blend_source_error(source, on_modal=on_modal):
            raise HTTPException(status_code=422, detail=blocked)
        model_names.append(key)
        model_sources.append(source)
        model_files[key] = year_files(source, forecast_years)
        model_layouts[key] = blend_model_layout(source.get("metadata") or {})
        model_years.append(source_year_range(source))

    missing = set().union(
        *(source_missing_years(s.get("metadata")) for s in [obs_source, *model_sources])
    )
    coverage = blend_year_coverage(source_year_range(obs_source), model_years, missing)
    splits = blend_years(body.params)
    source_errors = (
        blend_coverage_errors(forecast_years, coverage)
        + blend_split_errors(
            forecast_years, splits.training, splits.cv_holdout, splits.true_holdout
        )
        + [
            unpaired
            for source in model_sources
            if (unpaired := data_coverage.mismatch(obs_source, source))
        ]
        + grid_mismatch_errors(
            archive_grid_step(obs_source),
            ((source["name"], archive_grid_step(source)) for source in model_sources),
        )
        + blend_layout_errors(
            (source["name"], model_layouts[key])
            for key, source in zip(model_names, model_sources, strict=True)
        )
    )
    if source_errors:
        raise HTTPException(status_code=400, detail=" ".join(source_errors))

    # The guardrail chokepoint. Every entry point — the assistant's submit_blend
    # tool, POST /blends, and the manual UI form — passes through here, so a rule
    # checked here cannot be talked past in conversation or skipped with a direct
    # API call. The chat path also surfaces these findings before submitting (see
    # blend_domain._validation_for_config); this is what actually enforces them.
    findings = guardrails.check_blend(
        blend_years(body.params), len(model_names), guardrails.current()
    )
    guardrail_errors = guardrails.error_messages(findings)
    if guardrail_errors:
        raise HTTPException(status_code=400, detail=" ".join(guardrail_errors))

    warnings = historical_only_warning(
        blend_member(source["name"], source) for source in model_sources
    ) + guardrails.warning_messages(findings)

    job_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    region_id = obs_source.get("region") if obs_source else None
    region_def = (await load_catalog()).region(region_id or "")
    params = body.params
    blend_params = await _with_unit_outlines(params.model_dump(exclude_none=True), region_def)
    blend_params.update(
        blend_dates(params.cutoff_month_day, params.issue_end_month_day, params.ref_onset_month_day)
    )
    focus_area = _focus_area(blend_params)
    if area_error := area_data_error(focus_area, [obs_source, *model_sources]):
        raise HTTPException(status_code=400, detail=area_error)
    country = country_of(focus_area, region_def)
    config = {
        "job_type": "blend",
        "modal_app": settings.modal_blending_app_name,
        "modal_function": "run_blend_with_calendar",
        "modal_score_function": "score_live_forecast_with_calendar",
        "blend_name": body.name,
        "obs_dir": obs_dir,
        "obs_file_pattern": _file_pattern(obs_source),
        "model_files": model_files,
        "model_layouts": model_layouts,
        "model_names": model_names,
        "model_source_ids": list(body.model_ids),
        "forecast_years": forecast_years,
        "region_id": region_id,
        # Said outright so the blend does not have to read it off the region label.
        "use_adm3_domain": blend_units.on_sub_districts(country),
        "dataset_config": {"provider": "local", "source_id": body.obs_dataset_id},
        "blend_params": blend_params,
        "train_day_level_blend": trains_day_level_blend(body.train_day_level_blend),
        "gcs_cache_bucket": settings.gcs_data_bucket,
        "warnings": warnings,
    }

    runner = get_job_runner()
    async with get_db() as conn:
        await lock_for_update(conn)
        await conn.execute(sa.select(users.c.id).where(users.c.id == user_id).with_for_update())
        active_count = (
            await conn.execute(
                sa.select(sa.func.count())
                .select_from(jobs)
                .where(
                    jobs.c.user_id == user_id,
                    jobs.c.status.in_(ACTIVE_STATUSES),
                )
            )
        ).scalar_one()
        if active_count >= settings.max_active_jobs_per_user:
            raise HTTPException(status_code=429, detail="active job quota exceeded")
        result = await conn.execute(
            sa.insert(jobs)
            .values(
                id=job_id,
                user_id=user_id,
                dataset_id=body.obs_dataset_id,
                job_type="blend",
                status="queued",
                runner=runner.name,
                config_json=json.dumps(config),
                run_id=body.run_id,
                created_at=now,
                runner_request={"job_id": job_id, "resources": {"gpus": 0}},
            )
            .returning(jobs)
        )
        row = dict(result.mappings().fetchone())
        await audit(
            conn,
            "blend.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            metadata={"model_source_ids": list(body.model_ids)},
        )
        await usage(
            conn,
            "blend.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            quantity=1,
        )

    await _open_step(row, attribution)
    try:
        handle = await runner.submit(ExecutionRequest(job_id=job_id))
    except Exception as exc:
        async with get_db() as conn:
            await conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(
                    status="failed",
                    completed_at=datetime.now(UTC).isoformat(),
                    error=str(exc),
                )
            )
        raise HTTPException(status_code=400, detail=f"Blend submission failed: {exc}") from exc

    await _record_submission(job_id, handle)
    return blend_row_to_out(row, user_id, {source["id"]: source for source in model_sources})


# Where a forecast from models alone covers: an area, or the whole globe.
ForecastExtent = FocusArea | Literal["global"]


class ForecastParams(BaseModel):
    """Live forecast generation options. Unset fields fall back to the AI
    weather model registry's defaults (see server/config/forecast_models.yaml)."""

    init_time: str | None = None
    lead_hours: list[int] | None = None
    variables: list[str] | None = None
    # Which archived reanalysis/analysis a live rollout initializes from. Part
    # of a trajectory's identity (D6) — a GFS rollout is a different asset than
    # the same date from ERA5 — so it keys the shared trajectory store.
    init_source: Annotated[str, AfterValidator(parse_init_source)] = "gfs"
    # The part of the season to forecast; an open end runs to the season's own.
    first_issue_date: date | None = None
    last_issue_date: date | None = None
    # Smoke-test knob: shrink the season-long scoring loop to the most recent N
    # issue dates. Unset means the whole season-to-date.
    max_issue_dates: Annotated[int, Field(ge=1)] | None = None
    # A blended forecast always covers its blend's training area instead.
    extent: ForecastExtent | None = None

    @model_validator(mode="after")
    def _range_in_order(self) -> Self:
        first, last = self.first_issue_date, self.last_issue_date
        if first is not None and last is not None and first > last:
            raise ValueError(
                f"the first issue date, {first.isoformat()}, is after the last, {last.isoformat()}"
            )
        return self


def utc_today() -> date:
    """The date a forecast is planned against; the one clock read in planning."""
    return datetime.now(UTC).date()


def plan_live_season(
    members: list[str],
    sources_by_name: Mapping[str, dict | None],
    registry: dict,
    season: SeasonState,
    params: ForecastParams,
    *,
    today: date,
    lead_day: int = CANONICAL_LEAD_DAY,
    issue_dates_override: tuple[date, ...] | None = None,
    extent: Extent | None = None,
) -> SeasonPlan:
    """The frozen season plan a forecast job executes (see SeasonPlan).

    Each member runs the registry model its archive links to, laid out like that
    archive — cadence, units, extent — so the live season has the shape a blend
    over it was trained on. Issue dates run from the season window's onset
    search start to today, capped at its last issue date. A season that has not
    started, or has ended and was not asked for by year, is refused.
    """
    if issue_dates_override is None and season.refusal:
        raise HTTPException(status_code=409, detail=season.refusal)
    try:
        inputs = {
            name: (
                member_forecast_model(name, sources_by_name.get(name) or {}, registry),
                ArchiveLayout.parse((sources_by_name.get(name) or {}).get("metadata") or {}),
            )
            for name in members
        }
        if issue_dates_override is not None:
            if not issue_dates_override:
                raise PlanError("At least one issue date is required.")
            runs = tuple(
                ModelRun(
                    name, model, ROLLOUT_MM_PER_UNIT, extent or layout.extent, issue_dates_override
                )
                for name, (model, layout) in inputs.items()
            )
            season_key = season.window.start_year_on(issue_dates_override[-1])
            return SeasonPlan(season_key, params.init_source, lead_day, runs)
        return plan_season(
            inputs,
            season=season.year,
            season_start_month_day=season.window.starts,
            last_issue_month_day=season.window.ends,
            init_source=params.init_source,
            today=today,
            max_issue_dates=params.max_issue_dates,
            first_issue_date=params.first_issue_date,
            last_issue_date=params.last_issue_date,
            lead_day=lead_day,
            extent=extent,
        )
    except PlanError as exc:
        raise HTTPException(status_code=409, detail=f"This forecast can't run: {exc}") from exc


async def resolve_forecast_extent(params: ForecastParams) -> Extent | None:
    """The season extent a forecast from models asks for, with picked units
    reduced to the box around their outlines; None (each archive's own area) for a
    blended forecast or a stored one from models saved before forecasts had an extent."""
    if params.extent is None:
        return None
    if params.extent == "global":
        return GlobalGrid()
    try:
        area = await boundaries.attach_unit_outlines(params.extent, None)
        return croppable_bounds(Bounds(**area_bounds(area)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except boundaries.BoundaryUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# Two cells of the coarsest model grid (1°), so every model's season has at least
# two points along each axis: enough to crop to and to map.
MIN_EXTENT_DEGREES = 2.0


def croppable_bounds(bounds: Bounds) -> Bounds:
    """The bounds a season can be cropped to on every model's grid: a box narrower
    than MIN_EXTENT_DEGREES is widened about its centre. Raises ValueError for
    longitudes that mix the -180..180 and 0..360 conventions."""
    if bounds.lon_min < 0 and bounds.lon_max > 180:
        raise ValueError("The area's longitudes must lie within -180 to 180 or within 0 to 360.")
    lat_min, lat_max = _widened(bounds.lat_min, bounds.lat_max, -90.0, 90.0)
    lon_min, lon_max = _widened(
        bounds.lon_min, bounds.lon_max, -180.0, 180.0 if bounds.lon_min < 0 else 360.0
    )
    return Bounds(lat_min, lat_max, lon_min, lon_max)


def _widened(low: float, high: float, floor: float, ceiling: float) -> tuple[float, float]:
    """``low..high`` at least MIN_EXTENT_DEGREES wide, kept within ``floor..ceiling``."""
    pad = max(MIN_EXTENT_DEGREES - (high - low), 0.0) / 2
    low, high = low - pad, high + pad
    shift = max(floor - low, 0.0) - max(high - ceiling, 0.0)
    return low + shift, high + shift


def init_source_refusal(exc: HTTPException, lead: str, remedy: str) -> HTTPException | None:
    """A planning refusal reworded for a caller that can't change its init
    source or models, such as a saved forecast or a schedule, or None when the
    refusal is about something else. `remedy` may name the usable sources as
    {allowed}; a model that can't start this season is to be left out instead."""
    cause = exc.__cause__
    if isinstance(cause, UnsupportedInitSource):
        detail = f"{lead} {cause.problem} {remedy.format(allowed=cause.allowed)}"
    elif isinstance(cause, IssueDatesBeforeInitData):
        detail = f"{lead} {cause.problem} Create a new one without {cause.member}."
    else:
        return None
    return HTTPException(status_code=409, detail=detail)


def refuse_init_source_the_models_cant_use(
    basis: ForecastBasis, init_source: str, registry: dict
) -> None:
    """Refuse an init source one of the basis's live models can't start from,
    before anything is saved that would run from it."""
    for name in basis.forecast_model_ids:
        try:
            model = member_forecast_model(name, basis.sources_by_name.get(name) or {}, registry)
            refuse_unsupported_init_source(model.name_for(name), model.init_sources, init_source)
        except UnsupportedInitSource as exc:
            raise HTTPException(
                status_code=422, detail=f"{exc.problem} Schedule it from {exc.allowed} instead."
            ) from exc
        except PlanError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def member_forecast_model(member: str, source: dict, registry: dict) -> ForecastModel:
    entry = forecast_model_by_id(registry, linked_forecast_model_id(source))
    if entry is None:
        raise PlanError(f"{member} isn't linked to a live forecast model")
    return ForecastModel.parse(entry)


def forecast_generation_gpus(model_ready: dict[str, bool]) -> int:
    """GPUs a forecast submission needs, given each model's trajectory-set
    readiness: 0 when every set already covers the season (GPU-free scoring
    against the cache), 1 when any set needs a rollout — a cold model's
    full-season generation or a stale set's gap-fill. Either rollout is open to
    any user; the raw-forecast cache means a cold model is paid for only once.
    """
    return 0 if all(model_ready.values()) else 1


async def season_cache_readiness(conn, plan: SeasonPlan) -> dict[str, bool]:
    """Whether each planned model's shared season cache already holds every
    issue date the plan needs."""
    season = str(plan.season)
    return {
        member: await trajectory_sets.set_is_ready(
            conn,
            model_name=member,
            init_source=plan.init_source,
            season=season,
            needed_dates=dates,
        )
        for member, dates in plan.covered_dates().items()
    }


# Validation context for a request rebuilt from a stored forecast or schedule.
# Ones from models saved before forecasts had an extent replay without one and
# cover each model archive's own area, as they did when they were submitted.
STORED_REQUEST = {"stored_request": True}


def replays_stored_request(info: ValidationInfo) -> bool:
    return bool(info.context and info.context.get("stored_request"))


class ForecastCreate(BaseModel):
    """A forecast request: a trained blend to score, or model archives to run raw.

    A blended forecast scores its models' live season against the blend's
    trained weights. A raw forecast (``models``) only rolls each model's season
    out and publishes it, with no blended probabilities.
    """

    blend_id: Annotated[str, Field(min_length=1)] | None = None
    models: (
        Annotated[
            list[str],
            Field(min_length=1, description="Model data source ids to forecast with, unblended."),
        ]
        | None
    ) = None
    forecast_model_ids: list[str] | None = Field(
        default=None, description="Blend members to roll out; defaults to every member."
    )
    params: ForecastParams = ForecastParams()
    season_year: Annotated[int, Field(ge=1900, le=2200)] | None = Field(
        default=None,
        description="Season to forecast; defaults to this year's. A past year is a re-forecast.",
    )
    season: SeasonWindow | None = Field(
        default=None,
        description=(
            "Season to forecast over. For new blends, only issue dates within both "
            "the requested season and the training window are eligible."
        ),
    )
    run_id: str | None = None

    @model_validator(mode="after")
    def _one_basis(self, info: ValidationInfo) -> Self:
        if (self.blend_id is None) == (self.models is None):
            raise ValueError(
                "a forecast needs exactly one of blend_id (a trained blend) or models "
                "(model data sources to forecast with, unblended)"
            )
        if self.models is not None:
            if len(set(self.models)) != len(self.models):
                raise ValueError("models lists the same data source twice")
            if self.forecast_model_ids is not None:
                raise ValueError(
                    "forecast_model_ids picks members of a blend; list the models to run "
                    "in models instead"
                )
            if self.params.extent is None and not replays_stored_request(info):
                raise ValueError("Choose your study area or Global for this forecast.")
        elif self.params.extent is not None:
            raise ValueError("A blended forecast covers its blend's area; it takes no extent.")
        return self


class ForecastOut(BaseModel):
    id: str
    blend_id: str
    blended: bool
    status: str
    forecast_model_ids: list[str]
    init_time: str | None = None
    init_source: str = "gfs"
    region_id: str | None = None
    created_at: str
    completed_at: str | None = None
    error: str | None = None
    is_owner: bool = True
    visibility: str = "private"
    run_id: str | None = None


def forecast_row_to_out(row: dict, current_user_id: str | None) -> ForecastOut:
    cfg = json.loads(row.get("config_json") or "{}")
    is_owner = (current_user_id is None) or (row.get("user_id") == current_user_id)
    return ForecastOut(
        id=row["id"],
        blend_id=cfg.get("blend_id") or "",
        blended=bool(cfg.get("blend_id")),
        status=row["status"],
        forecast_model_ids=cfg.get("forecast_model_ids") or [],
        init_time=cfg.get("init_time"),
        init_source=cfg.get("init_source") or "gfs",
        region_id=cfg.get("region_id"),
        created_at=row["created_at"],
        completed_at=row.get("completed_at"),
        error=row.get("error"),
        is_owner=is_owner,
        visibility=row.get("visibility") or "private",
        run_id=row.get("run_id"),
    )


async def _resolve_parent_blend(blend_id: str, user_id: str) -> dict:
    async with get_db() as conn:
        row = (
            (await conn.execute(sa.select(jobs).where(jobs.c.id == blend_id))).mappings().fetchone()
        )
    if not row or row["job_type"] != "blend":
        raise HTTPException(status_code=404, detail=f"Unknown blend: {blend_id!r}")
    if row["user_id"] != user_id and (row.get("visibility") or "private") not in (
        "shared",
        "example",
    ):
        raise HTTPException(status_code=404, detail=f"Unknown blend: {blend_id!r}")
    if row["status"] != "complete":
        raise HTTPException(
            status_code=409,
            detail=f"Blend is not complete (status: {row['status']})",
        )
    return dict(row)


class ForecastRefreshOut(BaseModel):
    forecast: ForecastOut
    # True when nothing the forecast scores has changed since it ran, so no new
    # run was started and `forecast` is the one that was asked to update.
    up_to_date: bool


@dataclass(frozen=True)
class ForecastJob:
    """A forecast job built from a request, ready to submit."""

    dataset_id: str
    run_id: str | None
    plan: SeasonPlan
    config: dict
    season: SeasonState | None = None


@dataclass(frozen=True)
class ForecastBasis:
    """What a forecast request runs, before its season is planned: every model
    it needs a live season for, each model's archive, the season window, and the
    blend it is scored against, if any."""

    model_names: list[str]
    # The models to roll out: a blend request may name a subset of its members.
    forecast_model_ids: list[str]
    sources_by_name: dict[str, dict | None]
    window: SeasonWindow
    dataset_id: str
    region_id: str | None
    # Job config fields naming the blend, or recording that there is none.
    blend_fields: dict
    # The request's subject in a refusal: "This blend" or "These models".
    subject: str

    def blockers(self) -> list[str]:
        """Why a model keeps this forecast from running live; empty when none."""
        return live_forecast_blockers(
            blend_member(name, self.sources_by_name.get(name) or {}) for name in self.model_names
        )


# What a forecast's scores depend on: the seasons it rolls out, the blend it
# scores them against, and whether that blend's day-level forest had landed
# (live scoring applies the forest only once it exists).
_SCORED_INPUTS = ("season_plan", "blend_config_snapshot", "blend_day_level_completed_at")


def scores_same_inputs(config: dict, saved_config: dict) -> bool:
    """Whether a forecast job config scores exactly what a saved one already
    scored. Compared as JSON, the form a saved config is read back in."""

    def scored(cfg: dict) -> dict:
        return json.loads(json.dumps({key: cfg.get(key) for key in _SCORED_INPUTS}))

    return scored(config) == scored(saved_config)


def _day_level_completed_at(blend_row: dict) -> str | None:
    if blend_row.get("day_level_status") != day_level_blends.COMPLETE:
        return None
    return blend_row.get("day_level_completed_at")


async def create_forecast_for_user(
    body: ForecastCreate, user_id: str, *, attribution: ledger.Attribution
) -> ForecastOut:
    """Submit a live-forecast job: run the blend's models forward and score them."""
    return await submit_forecast_job(
        await build_forecast_job(body, user_id), user_id, attribution=attribution
    )


async def resolve_forecast_basis(body: ForecastCreate, user_id: str) -> ForecastBasis:
    """The models, archives, season window and blend a forecast request names,
    checked against what the caller can see."""
    if body.blend_id is not None:
        return await _blend_basis(body, body.blend_id, user_id)
    return await _models_basis(body, body.models or [], user_id)


async def _blend_basis(body: ForecastCreate, blend_id: str, user_id: str) -> ForecastBasis:
    blend_row = await _resolve_parent_blend(blend_id, user_id)
    blend_config = json.loads(blend_row.get("config_json") or "{}")
    # Where the blend's training run published its artifacts. The live-scoring
    # step applies coefs_blended_model_global_final.pkl from here instead of
    # retraining the CV; blends trained before that artifact existed fall back
    # to retraining.
    blend_config["blend_output_uri"] = get_storage().job_output_uri(blend_id)[0]
    window = _blend_window(blend_config, body.season)
    _score_through(blend_config, window)

    model_names: list[str] = blend_config.get("model_names") or []
    # Live inference runs the forecast_models.yaml model each member's archive
    # is linked to at registration, while the member name stays the key
    # everywhere: score_live_forecast_bundle joins the live model's output back
    # into the blend's formula by that name (the `diff_<model>_qx` terms).
    requested = set(body.forecast_model_ids) if body.forecast_model_ids else set(model_names)
    unknown = sorted(requested - set(model_names))
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Model(s) not part of this blend: {', '.join(unknown)}",
        )
    if not requested:
        raise HTTPException(status_code=400, detail="Blend has no models to forecast")
    # The archived sources the blend was trained from. Deliberately not scoped
    # to the caller: running someone else's shared blend needs its members'
    # cadence, extent, and grid, or the rollout silently produces a differently
    # shaped season than the blend was trained on. Sharing a blend therefore
    # shares these technical parameters. Keep it to those — never copy the
    # source's `path` or validation error into the job.
    model_source_ids: list[str] = blend_config.get("model_source_ids") or []
    sources_by_name: dict[str, dict | None] = {}
    for name, source_id in zip(model_names, model_source_ids, strict=True):
        sources_by_name[name] = (
            await data_source_service.get_source(source_id) if source_id else None
        )
    obs_source = await data_source_service.get_source(blend_row["dataset_id"])
    _require_readable_training_files(blend_config, obs_source, sources_by_name)
    _require_stageable_training_files(blend_config, obs_source, sources_by_name)
    # The blockers cover every member, not just the requested subset: live
    # scoring applies the blend's whole formula, so it needs a rolled-out season
    # for each member (score_live_forecast_bundle rejects a bundle set that is
    # missing one). Without this, a request for only the runnable members is
    # accepted and then fails during scoring, after the rollout has been paid for.
    return ForecastBasis(
        model_names=model_names,
        forecast_model_ids=sorted(requested),
        sources_by_name=sources_by_name,
        window=window,
        dataset_id=blend_row["dataset_id"],
        region_id=blend_config.get("region_id"),
        blend_fields={
            "blend_id": blend_id,
            # Frozen at submission time so a later edit to the blend doesn't
            # retroactively change a forecast job already queued.
            "blend_config_snapshot": blend_config,
            "blend_day_level_completed_at": _day_level_completed_at(blend_row),
        },
        subject="This blend",
    )


def _blend_window(blend_config: dict, requested: SeasonWindow | None) -> SeasonWindow:
    if requested is not None and requested.crosses_new_year:
        raise HTTPException(
            status_code=409,
            detail=(
                f"A blend forecasts one calendar year at a time, and the season {requested.name} "
                "runs into the next year. Choose a season that ends in the year it starts, or "
                "forecast from models only."
            ),
        )
    try:
        return seasons.blend_season_window(blend_config.get("blend_params") or {}, requested)
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"This blend's season dates don't make a season to forecast: {exc}",
        ) from exc


def _score_through(blend_config: dict, window: SeasonWindow) -> None:
    """Make the blend's scoring cover the same last issue date the plan rolls out
    to. Left unset when it is already the date scoring uses, so blends and their
    saved forecasts stay exactly as they were."""
    params = blend_config.get("blend_params") or {}
    if window.ends != (params.get("issue_end_month_day") or seasons.DEFAULT_SEASON_END):
        blend_config["blend_params"] = {**params, "issue_end_month_day": window.ends}


async def _resolve_forecast_model_source(model_id: str, user_id: str) -> dict:
    """A registered model data source, or a packaged live model named by its id:
    a raw rollout needs no archive."""
    source = await data_source_service.get_source(model_id)
    entry = forecast_model_by_id(get_packaged_forecast_models(), model_id)
    if source is None and entry is not None:
        return {
            "id": entry["id"],
            "name": forecast_model_display_name(entry),
            "kind": "model",
            "status": "ready",
            "metadata": {"forecast_model_id": entry["id"]},
        }
    return _checked_model_source(source, model_id, user_id)


async def _models_basis(body: ForecastCreate, source_ids: list[str], user_id: str) -> ForecastBasis:
    # The same owner-or-shared and readiness checks a blend applies to its members,
    # plus direct live forecast model IDs from forecast_models.yaml for raw rollouts.
    sources = [await _resolve_forecast_model_source(source_id, user_id) for source_id in source_ids]
    names = [_blend_model_key(source["name"]) for source in sources]
    if len(set(names)) != len(names):
        raise HTTPException(status_code=400, detail="Two of these models share a name")
    regions = {source.get("region") for source in sources}
    return ForecastBasis(
        model_names=names,
        forecast_model_ids=sorted(names),
        sources_by_name=dict(zip(names, sources, strict=True)),
        window=body.season or SeasonWindow(),
        dataset_id=source_ids[0],
        region_id=regions.pop() if len(regions) == 1 else None,
        blend_fields={
            "blend_id": None,
            "blend_config_snapshot": None,
            "blend_day_level_completed_at": None,
            "model_source_ids": list(source_ids),
        },
        subject="These models",
    )


async def build_forecast_job(
    body: ForecastCreate,
    user_id: str,
    *,
    today: date | None = None,
    lead_day: int = CANONICAL_LEAD_DAY,
    issue_dates_override: tuple[date, ...] | None = None,
    schedule_id: str | None = None,
) -> ForecastJob:
    """The forecast job a request asks for: its blend or models checked, its
    season resolved and planned as of today, and its job config frozen."""
    basis = await resolve_forecast_basis(body, user_id)
    blockers = basis.blockers()
    if blockers:
        raise HTTPException(
            status_code=400,
            detail=f"{basis.subject} cannot run as a live forecast. " + " ".join(blockers),
        )

    registry = get_packaged_forecast_models()
    known_variables = set(registry.get("variables") or [])
    variables = body.params.variables or list(registry.get("variables") or [])
    unknown_variables = sorted(set(variables) - known_variables)
    if unknown_variables:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported forecast variables: {', '.join(unknown_variables)}",
        )
    lead_hours = body.params.lead_hours or list(registry.get("default_lead_hours") or [])

    effective_today = today or utc_today()
    season = resolve_season(basis.window, effective_today, body.season_year)
    plan = plan_live_season(
        basis.forecast_model_ids,
        basis.sources_by_name,
        registry,
        season,
        body.params,
        today=effective_today,
        lead_day=lead_day,
        issue_dates_override=issue_dates_override,
        extent=await resolve_forecast_extent(body.params),
    )

    config = {
        "job_type": "forecast",
        "modal_app": settings.modal_forecast_app_name,
        "modal_function": settings.modal_forecast_function_name,
        **basis.blend_fields,
        "forecast_model_ids": basis.forecast_model_ids,
        # What the runners execute and the coverage markers record. The fields
        # beside it are the request as submitted, kept for display and re-runs.
        "season_plan": plan.to_dict(),
        "season_window": basis.window.model_dump(),
        "season_year": body.season_year,
        "season": body.season.model_dump() if body.season else None,
        "init_source": plan.init_source,
        "max_issue_dates": body.params.max_issue_dates,
        **body.params.model_dump(
            mode="json", include={"first_issue_date", "last_issue_date", "extent"}
        ),
        "region_id": basis.region_id,
        "init_time": body.params.init_time,
        "lead_hours": lead_hours,
        "variables": variables,
        "gcs_cache_bucket": settings.gcs_data_bucket,
    }
    if schedule_id is not None:
        config["schedule_id"] = schedule_id
    return ForecastJob(
        dataset_id=basis.dataset_id,
        run_id=body.run_id,
        plan=plan,
        config=config,
        season=season,
    )


async def submit_forecast_job(
    job: ForecastJob, user_id: str, *, attribution: ledger.Attribution
) -> ForecastOut:
    """Queue a built forecast job and hand it to the job runner.

    A run whose season is fully cached scores for free (GPU-free); any run that
    needs a rollout — a cold model's full season or a stale set's gap-fill —
    requests one GPU. See forecast_generation_gpus.

    Works with either job runner: locally via the `forecast` pixi environment
    (envs/forecast_entrypoint.py, requires a GPU host — see the
    `self-host-local-gpu` deployment profile) or via the Modal app, exactly
    like blend/benchmark submission already does.
    """
    forecast_model_ids: list[str] = job.config["forecast_model_ids"]
    # Gate against the shared trajectory store. The expensive season rollout is
    # deterministic and model-scoped, so it is generated once (by whichever
    # user's forecast first needs it) and every later run scores against the
    # cache for free. The coverage markers record the same plan, so a set they
    # mark complete satisfies this gate on the next run.
    init_source = job.plan.init_source
    season = str(job.plan.season)
    season_store_prefix = (
        f"gs://{settings.gcs_data_bucket}/season-forecasts"
        if settings.gcs_data_bucket
        else "season-forecasts"
    )
    async with get_db() as conn:
        model_ready = await season_cache_readiness(conn, job.plan)
    gpus = forecast_generation_gpus(model_ready)

    job_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    runner = get_job_runner()
    async with get_db() as conn:
        await lock_for_update(conn)
        await conn.execute(sa.select(users.c.id).where(users.c.id == user_id).with_for_update())
        active_count = (
            await conn.execute(
                sa.select(sa.func.count())
                .select_from(jobs)
                .where(
                    jobs.c.user_id == user_id,
                    jobs.c.status.in_(ACTIVE_STATUSES),
                )
            )
        ).scalar_one()
        if active_count >= settings.max_active_jobs_per_user:
            raise HTTPException(status_code=429, detail="active job quota exceeded")
        result = await conn.execute(
            sa.insert(jobs)
            .values(
                id=job_id,
                user_id=user_id,
                dataset_id=job.dataset_id,
                job_type="forecast",
                status="queued",
                runner=runner.name,
                config_json=json.dumps(job.config),
                run_id=job.run_id,
                created_at=now,
                runner_request={"job_id": job_id, "resources": {"gpus": gpus}},
            )
            .returning(jobs)
        )
        row = dict(result.mappings().fetchone())
        # Ensure a trajectory-set row exists per model so coverage can be
        # marked on completion and the admin coverage view can see it.
        for name in forecast_model_ids:
            await trajectory_sets.create_or_get_set(
                conn,
                model_id=name,
                model_name=name,
                init_source=init_source,
                season=season,
                triggered_by_user_id=user_id,
                storage_prefix=season_store_prefix,
            )
        await audit(
            conn,
            "forecast.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            metadata={"blend_id": job.config["blend_id"], "forecast_model_ids": forecast_model_ids},
        )
        await usage(
            conn,
            "forecast.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            quantity=1,
        )

    await _open_step(row, attribution)
    try:
        handle = await runner.submit(ExecutionRequest(job_id=job_id))
    except Exception as exc:
        async with get_db() as conn:
            await conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(
                    status="failed",
                    completed_at=datetime.now(UTC).isoformat(),
                    error=str(exc),
                )
            )
        raise HTTPException(status_code=400, detail=f"Forecast submission failed: {exc}") from exc

    await _record_submission(job_id, handle)
    return forecast_row_to_out(row, user_id)


async def refresh_forecast_for_user(
    forecast_id: str,
    user_id: str,
    *,
    force: bool = False,
    attribution: ledger.Attribution,
) -> ForecastRefreshOut:
    """Re-run an existing forecast with its ORIGINAL generation parameters,
    unless it already scored everything a re-run would.

    The season rollout is cumulative and cache-backed, so an "update" should
    land on the same trajectory set as the first run — reusing every cached
    issue date and only rolling out the ones that have since elapsed. That only
    holds if we replay the frozen spec (init source, init window, init time);
    falling back to submission defaults would target a different set (e.g. the
    full season instead of the original's recent-N window) and miss the cache.
    Mirrors the benchmark rerun path: read the frozen config, rebuild the
    request, and rebuild the job from it.

    A completed forecast whose rebuilt job scores the same inputs (no issue
    date has elapsed and its blend is unchanged) is returned as up to date
    without starting a run: a re-run would only reproduce it. `force` runs it
    anyway, for what the comparison can't see — a scoring fix in a deploy, or a
    rebuilt trajectory cache.
    """
    row = await readable_forecast(forecast_id, user_id)
    cfg = json.loads(row["config_json"] or "{}")
    try:
        job = await build_forecast_job(saved_forecast_request(cfg, row["run_id"]), user_id)
    except HTTPException as exc:
        refusal = init_source_refusal(
            exc,
            "This forecast can't be updated:",
            "Create a new forecast that starts from {allowed}.",
        )
        if refusal is None:
            raise
        raise refusal from exc
    if not force and row["status"] == "complete" and scores_same_inputs(job.config, cfg):
        return ForecastRefreshOut(forecast=forecast_row_to_out(row, user_id), up_to_date=True)
    return ForecastRefreshOut(
        forecast=await submit_forecast_job(job, user_id, attribution=attribution),
        up_to_date=False,
    )


async def readable_forecast(forecast_id: str, user_id: str) -> dict:
    """A forecast job the user owns, or one shared with everyone."""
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
    return dict(row)


def saved_forecast_request(cfg: dict, run_id: str | None) -> ForecastCreate:
    """The request a stored forecast replays: the same blend or models, settings
    and season window, on the season _replayed_season_year picks."""
    params = _saved_forecast_params(cfg)
    basis = (
        {"models": cfg["model_source_ids"]}
        if cfg.get("model_source_ids")
        else {
            "blend_id": cfg.get("blend_id") or None,
            "forecast_model_ids": cfg.get("forecast_model_ids") or None,
        }
    )
    try:
        return ForecastCreate.model_validate(
            {
                **basis,
                "params": params,
                "season_year": _replayed_season_year(cfg, utc_today()),
                "season": cfg.get("season"),
                "run_id": run_id,
            },
            context=STORED_REQUEST,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=409, detail=f"This forecast can't be updated: {exc.errors()[0]['msg']}"
        ) from exc


def _replayed_season_year(cfg: dict, today: date) -> int | None:
    """The season an update plans. A forecast asked for by year stays on it, and
    so does one asked for by issue dates, since those are dates in the season it
    planned. Otherwise an update follows the current season while one is under
    way, and between seasons it stays on the season it planned, so updating
    after the season ends fills in that season's last issue dates (or is up to
    date) instead of being refused."""
    if cfg.get("season_year") is not None:
        return cfg["season_year"]
    planned = cfg.get("season_plan")
    if not isinstance(planned, dict) or planned.get("season") is None:
        return None
    if cfg.get("first_issue_date") or cfg.get("last_issue_date"):
        return int(planned["season"])
    window = SeasonWindow.model_validate(cfg.get("season_window") or {})
    if resolve_season(window, today).phase == "in_season":
        return None
    return int(planned["season"])


def _saved_forecast_params(cfg: dict) -> ForecastParams:
    """The request a stored forecast was submitted with. Jobs saved before a
    setting was restricted (e.g. an init source no longer offered) can't be
    re-run as they were, so they are refused rather than silently changed."""
    try:
        return ForecastParams(
            init_time=cfg.get("init_time"),
            init_source=cfg.get("init_source") or "gfs",
            # Older jobs saved 0 to mean "no trim", which None now means.
            max_issue_dates=cfg.get("max_issue_dates") or None,
            first_issue_date=cfg.get("first_issue_date"),
            last_issue_date=cfg.get("last_issue_date"),
            lead_hours=cfg.get("lead_hours"),
            variables=cfg.get("variables"),
            extent=cfg.get("extent"),
        )
    except ValidationError as exc:
        fields = ", ".join(sorted({str(error["loc"][0]) for error in exc.errors()}))
        raise HTTPException(
            status_code=409,
            detail=f"This forecast can't be updated: its saved {fields} is no longer supported.",
        ) from exc


class InvalidBenchmarkSettings(ValueError):
    """Benchmark settings that do not parse; the message names each invalid field."""


_FILE_SETTINGS = ("nc_mask", "thresh_file", "ref_model_dir")


def _training_files(
    blend_config: dict, obs_source: dict | None, sources_by_name: dict[str, dict | None]
) -> Iterable[tuple[str, dict | None]]:
    """Each file or folder a blend trained on, beside the source it was read from."""
    if blend_config.get("obs_dir"):
        yield blend_config["obs_dir"], obs_source
    for name, uris in (blend_config.get("model_files") or {}).items():
        for uri in uris:
            yield uri, sources_by_name.get(name)


def _require_readable_training_files(
    blend_config: dict, obs_source: dict | None, sources_by_name: dict[str, dict | None]
) -> None:
    """A forecast may retrain from its blend's saved inputs, so they are checked the
    same way a new blend's sources are."""
    for uri, source in _training_files(blend_config, obs_source, sources_by_name):
        # A removed or unrecorded source has no owner left to exempt, so its files are held to the user rule.
        admin_registered = source is not None and data_source_service.registered_by_admin(source)
        if data_source_service.file_location_error(uri, admin_registered=admin_registered):
            raise HTTPException(status_code=409, detail=_unreadable_training_detail(source))


def _require_stageable_training_files(
    blend_config: dict, obs_source: dict | None, sources_by_name: dict[str, dict | None]
) -> None:
    """A forecast reuses its blend's saved inputs, so they meet the same store rule as a new blend's."""
    on_modal = get_job_runner().name == "modal"
    training_files = _training_files(blend_config, obs_source, sources_by_name)
    if any(_modal_cannot_stage_for_blend(uri, on_modal=on_modal) for uri, _ in training_files):
        raise HTTPException(
            status_code=422,
            detail="This blend was trained on data kept in s3:// buckets, which forecasts can't read yet.",
        )


def _unreadable_training_detail(source: dict | None) -> str:
    if source is None:
        return (
            "This blend has no record of the data source one of its inputs came from, so its "
            "training data can no longer be read; train a new blend from the current sources."
        )
    return "This blend's training data can no longer be read; train the blend again."


def _require_cloud_paths(paths: dict[str, str | None]) -> None:
    """Shared deployments only take gs:// URLs for job files.

    The runner opens these files itself, so a host or container path would
    let a job read files there rather than its data.
    """
    if settings.deployment_mode != "shared":
        return
    local = [name for name, path in paths.items() if path and not path.startswith("gs://")]
    if local:
        raise InvalidBenchmarkSettings(
            f"Invalid benchmark settings: {', '.join(local)} must be gs:// URLs on this deployment"
        )


def _require_readable_job_files(paths: dict[str, str | None]) -> None:
    """Job files a user names are read from the same places a user's sources may be.

    Admins are held to it too: these settings name files directly rather than through a
    registered source, so there is no admin-registered owner to exempt.
    """
    refused = [
        name
        for name, path in paths.items()
        if path and data_source_service.file_location_error(path, admin_registered=False)
    ]
    if refused:
        raise InvalidBenchmarkSettings(
            f"Invalid benchmark settings: {', '.join(refused)} must be a plain "
            "gs://<bucket>/<path> outside the platform's own buckets"
        )


def parse_romp_params(params: dict, model: type[RompParams] = RompParams) -> RompParams:
    try:
        parsed = model.model_validate(params)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise InvalidBenchmarkSettings(f"Invalid benchmark settings: {problems}") from exc
    job_files = {name: getattr(parsed, name) for name in _FILE_SETTINGS}
    _require_cloud_paths(job_files)
    _require_readable_job_files(job_files)
    return parsed


def parse_benchmark_settings(params: dict) -> dict:
    """Parse settings assembled from the request, model, region, and source metadata.

    Raises a 422 naming each invalid field. Returns the canonical JSON form
    stored with the job and handed to ROMP.
    """
    try:
        parsed = parse_romp_params(params, ResolvedRompParams)
    except InvalidBenchmarkSettings as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        key: value for key, value in parsed.model_dump(mode="json").items() if value is not None
    }


def _focus_area(params: dict) -> FocusArea | None:
    return parse_focus_area(params["focus_area"]) if params.get("focus_area") else None


async def _with_unit_outlines(params: dict, region_def: dict | None) -> dict:
    """Picked administrative units need their outlines frozen into the job."""
    if not params.get("focus_area"):
        return params
    if params.get("nc_mask"):
        raise HTTPException(
            status_code=400,
            detail="Choose either an area of interest or a custom mask file, not both.",
        )
    try:
        area = await boundaries.attach_unit_outlines(
            parse_focus_area(params["focus_area"]), region_def
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except boundaries.BoundaryUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {**params, "focus_area": area.model_dump(mode="json")}


def _is_probabilistic_source(meta: Mapping[str, Any]) -> bool:
    forecast_dims = meta.get("forecast_dims")
    return bool(meta.get("probabilistic")) or (
        isinstance(forecast_dims, Mapping) and "member" in forecast_dims
    )


def _ref_model_spatial_error(
    ref_model_source: Mapping[str, Any],
    observation_source: Mapping[str, Any],
    model_source: Mapping[str, Any],
    region_def: Mapping[str, Any] | None,
    focus_area: FocusArea | None,
    romp_params: Mapping[str, Any],
) -> str | None:
    ref_bounds = data_coverage.bounds_of(ref_model_source)
    if ref_bounds is None:
        return None
    ref_name = ref_model_source["name"]
    focus_box = area_bounds(focus_area) if focus_area is not None else None
    if focus_box is not None and data_coverage.overlap(focus_box, ref_bounds) is None:
        return f"Reference model {ref_name!r} does not overlap {area_label(focus_area)}."
    if region_def is not None and not data_coverage.reaches(region_def, ref_model_source):
        return f"Reference model {ref_name!r} does not reach {region_def['display_name']}."
    known_boxes = [
        box
        for box in (
            data_coverage.bounds_of(observation_source),
            data_coverage.bounds_of(model_source),
            data_coverage.box_of(romp_params),
            focus_box,
            ref_bounds,
        )
        if box is not None
    ]
    if len(known_boxes) >= 2 and data_coverage.overlap(*known_boxes) is None:
        return (
            f"Reference model {ref_name!r} does not overlap the selected observations, "
            "model, and scoring area."
        )
    return None


async def preview_benchmark_coverage(
    body: benchmark_coverage.BenchmarkCoverageRequest, user_id: str
):
    sources = []
    model_ids = dict.fromkeys(body.model_ids)
    if len(model_ids) > 32:
        raise HTTPException(
            status_code=422,
            detail="Choose at most 32 models for an area check, including the reference model.",
        )
    if body.dataset_id in model_ids:
        raise HTTPException(status_code=404, detail="Data source not found")
    for source_id in [body.dataset_id, *model_ids]:
        kind = "obs" if source_id == body.dataset_id else "model"
        source = await data_source_service.get_source(source_id)
        if (
            not source
            or source["kind"] != kind
            or not data_source_service.visible_to(source, user_id)
        ):
            raise HTTPException(status_code=404, detail="Data source not found")
        if source.get("status") != "ready":
            raise HTTPException(status_code=409, detail="A selected data source is not ready.")
        sources.append(source)
    region = (await load_catalog()).region(body.region or sources[0].get("region") or "")
    params = await _with_unit_outlines({"focus_area": body.focus_area.model_dump()}, region)
    return await benchmark_coverage.check_coverage(
        parse_focus_area(params["focus_area"]), sources, preview=True
    )


async def create_job_for_user(
    body: JobCreate, user_id: str, *, attribution: ledger.Attribution
) -> JobOut:
    observation_source = await data_source_service.get_source(body.dataset_id)
    if not observation_source:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not data_source_service.visible_to(observation_source, user_id):
        raise HTTPException(status_code=404, detail="Dataset not found")
    if observation_source["kind"] != "obs":
        raise HTTPException(status_code=400, detail="Selected source is not observations")
    if observation_source.get("status") != "ready":
        raise HTTPException(
            status_code=409,
            detail=_not_ready_detail(
                observation_source, user_id, "Observation source is not ready"
            ),
        )

    model_source = await data_source_service.get_source(body.model_name)
    if not model_source or model_source["kind"] != "model":
        raise HTTPException(status_code=400, detail=f"Unknown model: {body.model_name!r}")
    if not data_source_service.visible_to(model_source, user_id):
        raise HTTPException(status_code=404, detail=f"Unknown model: {body.model_name!r}")
    if model_source.get("status") != "ready":
        raise HTTPException(
            status_code=409,
            detail=_not_ready_detail(model_source, user_id, "Model source is not ready"),
        )
    model_cfg = {
        **model_source["metadata"],
        "id": model_source["id"],
        "display_name": model_source["name"],
        "region": model_source.get("region") or "",
        "model_dir": _readable_path(model_source, user_id),
    }
    unpaired = data_coverage.mismatch(observation_source, model_source)
    if unpaired:
        raise HTTPException(status_code=400, detail=unpaired)
    grid_errors = grid_mismatch_errors(
        archive_grid_step(observation_source),
        [(model_source["name"], archive_grid_step(model_source))],
    )
    if grid_errors:
        raise HTTPException(status_code=400, detail=" ".join(grid_errors))
    obs_dir = await _resolve_obs_dir(body.dataset_id, user_id)

    ref_model_source: dict | None = None
    ref_model_dir: str | None = None
    ref_model_name: str | None = None
    ref_model_config: dict | None = None
    if body.params.ref_model_source_id:
        ref_id = body.params.ref_model_source_id
        ref_model_source = await data_source_service.get_source(ref_id)
        if not ref_model_source or not data_source_service.visible_to(ref_model_source, user_id):
            raise HTTPException(status_code=404, detail=f"Unknown reference model: {ref_id!r}")
        if ref_model_source["kind"] != "model":
            raise HTTPException(status_code=400, detail=f"Unknown reference model: {ref_id!r}")
        if ref_model_source.get("status") != "ready":
            raise HTTPException(
                status_code=409,
                detail=_not_ready_detail(
                    ref_model_source, user_id, "Reference model source is not ready"
                ),
            )
        ref_unpaired = data_coverage.mismatch(observation_source, ref_model_source)
        if ref_unpaired:
            raise HTTPException(status_code=422, detail=ref_unpaired)
        ref_grid_errors = grid_mismatch_errors(
            archive_grid_step(observation_source),
            [(ref_model_source["name"], archive_grid_step(ref_model_source))],
        )
        if ref_grid_errors:
            raise HTTPException(status_code=400, detail=" ".join(ref_grid_errors))
        ref_meta = ref_model_source.get("metadata") or {}
        ref_model_dir = _readable_path(ref_model_source, user_id)
        ref_model_name = romp_safe_model_name(ref_meta.get("romp_name") or ref_model_source["name"])
        try:
            ref_forecast_dims = parse_model_dims(ref_meta.get("forecast_dims"))
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid reference model forecast_dims: {exc}"
            ) from exc
        ref_model_config = {
            "model_var": ref_meta.get("model_var") or "tp",
            "file_pattern": ref_meta.get("file_pattern") or "{}.nc",
            "unit_cvt": ref_meta.get("unit_cvt"),
            "forecast_dims": ref_forecast_dims,
        }

    job_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()

    romp_params = body.params.model_dump(mode="json", exclude_none=True)
    if ref_model_name and "ref_model" not in romp_params:
        romp_params["ref_model"] = ref_model_name
    for key in (
        "date_filter_year",
        "probabilistic",
        "members",
        "start_date",
        "end_date",
        "start_year_clim",
        "end_year_clim",
        "init_days",
        "max_forecast_day",
    ):
        if key not in romp_params and model_cfg.get(key) is not None:
            romp_params[key] = model_cfg[key]

    # The region asked for, else the one the observations or the model are filed under.
    catalog = await load_catalog()
    region_id = (
        romp_params.get("region") or observation_source.get("region") or model_cfg.get("region", "")
    )
    region_def = catalog.region(region_id)
    romp_params = await _with_unit_outlines(romp_params, region_def)

    source_metadata = observation_source["metadata"] if observation_source else {}
    focus_area = _focus_area(romp_params)
    place = scoring_region.place_of(focus_area)
    if place:
        try:
            romp_params = scoring_region.scored_by_place(
                romp_params,
                place,
                source_metadata.get("spatial_bounds"),
                model_source["metadata"].get("spatial_bounds"),
            )
        except scoring_region.PlaceNotScorable as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        region_def = catalog.region_by_romp_name(romp_params["region"])
    else:
        if region_def and not data_coverage.reaches(region_def, observation_source, model_source):
            raise HTTPException(
                status_code=400,
                detail=f"The selected data does not reach {region_def['display_name']}.",
            )
        # A run with no region is scored where its two data sources overlap.
        romp_params = apply_region_params({"region": region_id or "custom", **romp_params}, catalog)
        if region_id in ("", "custom"):
            romp_params = apply_inferred_custom_bounds(
                romp_params,
                source_metadata,
                model_source["metadata"],
            )
    if focus_area and romp_params.get("focus_area"):
        sources = [observation_source, model_source]
        if ref_model_source:
            sources.append(ref_model_source)
        coverage = await benchmark_coverage.check_coverage(focus_area, sources)
        try:
            coverage.require_all()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if ref_model_source is not None and (
        ref_spatial_error := _ref_model_spatial_error(
            ref_model_source,
            observation_source,
            model_source,
            region_def,
            focus_area,
            romp_params,
        )
    ):
        raise HTTPException(status_code=422, detail=ref_spatial_error)
    try:
        model_missing = source_missing_years(model_source["metadata"])
        if ref_model_source is not None:
            model_missing |= source_missing_years(ref_model_source.get("metadata"))
        romp_params = skip_missing_years(
            romp_params,
            source_missing_years(source_metadata),
            model_missing,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "obs_file_pattern" not in romp_params and source_metadata.get("obs_file_pattern"):
        romp_params["obs_file_pattern"] = source_metadata["obs_file_pattern"]
    if "obs_var" not in romp_params and source_metadata.get("obs_var"):
        romp_params["obs_var"] = source_metadata["obs_var"]
    # ROMP on Modal learns the model pattern only from these settings.
    if "file_pattern" not in romp_params and model_cfg.get("file_pattern"):
        romp_params["file_pattern"] = model_cfg["file_pattern"]
    romp_params = parse_benchmark_settings(romp_params)
    forecast_days = romp_params.get("max_forecast_day") or DEFAULT_MAX_FORECAST_DAY
    fit_errors = onset_fit_errors(
        romp_params,
        forecast_days=forecast_days,
        forecast_steps=model_cfg.get("forecast_steps"),
        model_name=model_cfg["display_name"],
    )
    if fit_errors:
        raise HTTPException(status_code=400, detail=" ".join(fit_errors))
    if ref_model_source is not None:
        ref_meta = ref_model_source.get("metadata") or {}
        if romp_params.get("probabilistic") and not _is_probabilistic_source(ref_meta):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Reference model {ref_model_source['name']!r} is not probabilistic and "
                    "cannot be used for a probabilistic benchmark."
                ),
            )
        ref_fit_errors = onset_fit_errors(
            romp_params,
            forecast_days=forecast_days,
            forecast_steps=ref_meta.get("forecast_steps"),
            model_name=ref_model_source["name"],
        )
        if ref_fit_errors:
            raise HTTPException(status_code=422, detail=" ".join(ref_fit_errors))
    dataset_config = {
        "provider": "local",
        "source_id": body.dataset_id,
        "source_name": observation_source["name"] if observation_source else None,
        "region": observation_source.get("region") if observation_source else None,
        **source_metadata,
    }

    compute_e2s_metrics = bool(
        model_cfg.get("compute_e2s_metrics") or dataset_config.get("compute_e2s_metrics")
    )

    config = {
        "model_name": romp_safe_model_name(model_cfg.get("romp_name") or model_source["name"]),
        "model_display_name": model_source["name"],
        "model_source_id": body.model_name,
        "obs_dir": obs_dir,
        "model_dir": model_cfg["model_dir"],
        "model_config": model_cfg,
        "region_id": region_def["id"] if region_def else None,
        "region_name": (
            region_def["display_name"] if region_def else (area_label(place) if place else None)
        ),
        "romp_region": (
            (region_def.get("romp_name") or "custom") if region_def else romp_params.get("region")
        ),
        "dataset_config": dataset_config,
        "compute_e2s_metrics": compute_e2s_metrics,
        "romp_params": romp_params,
    }
    if ref_model_source is not None:
        config["ref_model"] = ref_model_name
        config["ref_model_dir"] = ref_model_dir
        config["ref_model_config"] = ref_model_config

    runner = get_job_runner()
    async with get_db() as conn:
        # On SQLite this takes the write lock up front; on PostgreSQL the
        # FOR UPDATE below serializes concurrent submissions per user.
        await lock_for_update(conn)
        await conn.execute(sa.select(users.c.id).where(users.c.id == user_id).with_for_update())
        active_count = (
            await conn.execute(
                sa.select(sa.func.count())
                .select_from(jobs)
                .where(
                    jobs.c.user_id == user_id,
                    jobs.c.status.in_(ACTIVE_STATUSES),
                )
            )
        ).scalar_one()
        if active_count >= settings.max_active_jobs_per_user:
            raise HTTPException(status_code=429, detail="active job quota exceeded")
        runner_request = {
            "job_id": job_id,
            "resources": {"gpus": 1},
            "timeout_seconds": None,
        }
        result = await conn.execute(
            sa.insert(jobs)
            .values(
                id=job_id,
                user_id=user_id,
                dataset_id=body.dataset_id,
                status="queued",
                runner=runner.name,
                config_json=json.dumps(config),
                run_id=body.run_id,
                created_at=now,
                runner_request=runner_request,
            )
            .returning(jobs)
        )
        row = dict(result.mappings().fetchone())
        await audit(
            conn,
            "job.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            metadata={"dataset_id": body.dataset_id, "model_source_id": body.model_name},
        )
        await usage(
            conn,
            "job.submitted",
            user_id=user_id,
            resource_type="job",
            resource_id=job_id,
            quantity=1,
        )

    storage = get_storage()
    # Remote runners (Modal) have no local workspace; only the local runner does.
    workspace = storage.job_dir(job_id) if storage.is_local else None
    await _open_step(row, attribution)
    try:
        handle = await runner.submit(
            ExecutionRequest(
                job_id=job_id,
                workspace=workspace,
                bundle_path=workspace,
                resources=ResourceRequest(),
            )
        )
    except Exception as exc:
        async with get_db() as conn:
            await conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(
                    status="failed",
                    completed_at=datetime.now(UTC).isoformat(),
                    error=str(exc),
                )
            )
        raise HTTPException(status_code=400, detail=f"Job submission failed: {exc}") from exc

    await _record_submission(job_id, handle)
    return row_to_job_out(row, user_id, catalog)
