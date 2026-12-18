"""Live AI weather forecast generation — season planning, earth2studio
rollouts, the trajectory store, and season assembly.

Deliberately self-contained: only stdlib and scientific-stack imports
(earth2studio, xarray, numpy) plus `ai_almanac_tools.bbox`, never anything
from `ai_almanac` — this is what lets the exact same file run in two places:

  - Bundled as a single file into the Modal image (see modal/forecasts_app.py,
    which is a thin wrapper handling only Modal-specific plumbing: GPU/image
    selection, the CPU/GPU split, the weights Volume, cross-app calls).
  - Imported normally inside the local `forecast` pixi environment (see
    envs/forecast_entrypoint.py), which has no Modal dependency at all.

The server builds a SeasonPlan at submission (plan_season, from registry
entries and archive metadata it looks up itself) and stores it in the job
config; runners parse it back with SeasonPlan.parse, which raises PlanError on
anything malformed, and pass it in with a store root (local path or gs:// URI).
This module has no opinion on where the registry, job config, or store live.
"""

from __future__ import annotations

import datetime as dt
import gc
import io
import math
import os
import re
import tarfile
import tempfile
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ai_almanac_tools.coords import lat_lon_names

# Bump when the reduction logic, units, or on-disk schema of a cached
# trajectory changes so stale entries become misses instead of being served
# with the wrong shape (D4). It is part of the cache key.
#   - 2: earth2studio 1.0 rollouts (GraphCast forcing refresh fixed, rain left
#     NaN at lead 0 instead of copied from the init data).
TRAJECTORY_CACHE_VERSION = 2

# Bumps of TRAJECTORY_CACHE_VERSION for one model started from one init source,
# for when only those stored trajectories are wrong, so the rest of the store
# stays warm. Registry ids are stored contracts, so keying on them is safe.
#   - AIFS and AIFS2 from GFS: their v1 rollouts read zeros for the soil,
#     skin-temperature and column-water fields (and, for AIFS2, the snow and
#     wave fields) GFS doesn't publish. 3 keeps them ahead of the v2 default.
TRAJECTORY_CACHE_VERSION_BUMPS: dict[tuple[str, str], int] = {
    ("aifs", "gfs"): 3,
    ("aifsens", "gfs"): 3,
    ("aifs2", "gfs"): 3,
    ("aifs2ens", "gfs"): 3,
}


def trajectory_cache_version(model_id: str, init_source: str) -> int:
    return TRAJECTORY_CACHE_VERSION_BUMPS.get((model_id, init_source), TRAJECTORY_CACHE_VERSION)


# Canonical rollout horizon for the trajectory store (D4). Real forecasts always
# store the full 45-day trajectory, so their rollouts never split across lead
# keys; smoke tests use a shorter TrajectoryKey.lead_day on purpose, under its
# own `lead{N}d` prefix.
CANONICAL_LEAD_DAY = 45


# ---------------------------------------------------------------------------
# earth2studio inference
# ---------------------------------------------------------------------------


# Selectable earth2studio analysis sources a live rollout can initialize from.
# Single source of truth for both resolve_data_source (which object to build)
# and the API's init-source list (what the UI offers as a dropdown). Both are
# zero-config, no-auth analysis sources whose ds(time, variable) output feeds
# earth2studio's deterministic(), and both carry the full model input vocab
# (soil, precip, ...) over a season-to-date:
#   - GFS: NOAA operational analysis (2021->present). The default — proven in
#     production for the registered models.
#   - IFS: ECMWF HRES operational analysis (2024-03->present), read from
#     Google's copy of ECMWF open data (DATA_SOURCE_OPTIONS).
#
# ERA5 is intentionally absent: NCAR_ERA5 (free, live) has no precip in its
# lexicon so it can't init precip models, and ARCO (free, complete) is frozen
# at 2025-12-31. The only free+live+complete ERA5 is CDS, which needs an API
# key — wire that (and its auth) before offering ERA5 here.
INIT_SOURCES: dict[str, dict[str, str]] = {
    "gfs": {"display_name": "GFS (NOAA)", "earth2studio_class": "GFS"},
    "ifs": {"display_name": "IFS (ECMWF)", "earth2studio_class": "IFS"},
}


@dataclass(frozen=True)
class InitDataFeed:
    """Where an init source publishes a day's 00Z analysis (``{ymd}`` is the
    issue date as YYYYMMDD), and how many hours after 00Z it usually lands."""

    url_template: str
    publish_delay_hours: int


# Keyed like INIT_SOURCES: the file a forecast scheduler checks for before
# starting a rollout from that source.
INIT_DATA_FEEDS: dict[str, InitDataFeed] = {
    "gfs": InitDataFeed(
        "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{ymd}/00/atmos/gfs.t00z.pgrb2.0p25.f000", 4
    ),
    "ifs": InitDataFeed(
        "https://storage.googleapis.com/ecmwf-open-data/{ymd}/00z/ifs/0p25/oper/{ymd}000000-0h-oper-fc.grib2",
        6,
    ),
}

# Keyed like INIT_SOURCES: constructor options for a source's earth2studio class.
DATA_SOURCE_OPTIONS: dict[str, dict] = {
    "ifs": {
        # Google's copy of ECMWF open data, the mirror INIT_DATA_FEEDS checks:
        # the same files as the AWS bucket, which throttled whole seasons of
        # IFS rollouts with 503s.
        "source": "google",
        # earth2studio downloads each IFS field on its own and waits 120 s after
        # every 503, so its default 600 s budget for one init time runs out after
        # a few throttled fields. Four dates of two init times each still fit a
        # rollout container's 6 h.
        "async_timeout": 30 * 60,
    },
}


def resolve_data_source(init_source: str):
    """Map an init-source name to its earth2studio data source object.

    The init source is part of a trajectory's identity (D6): the same model and
    date initialized from GFS versus ERA5 are different assets, so serving one
    for the other silently corrupts results. Register new earth2studio sources
    here by adding to INIT_SOURCES.
    """
    name = init_source.lower()
    entry = INIT_SOURCES.get(name)
    if entry is None:
        raise ValueError(
            f"Unknown forecast init source {init_source!r}; known: {sorted(INIT_SOURCES)}"
        )
    import earth2studio.data as e2s_data

    # No disk cache: every init date is fetched once (the trajectory store is
    # the cache), and on Modal the default cache root is the weights Volume, so
    # cached init data would be uploaded on every commit.
    source_class = getattr(e2s_data, entry["earth2studio_class"])
    return source_class(cache=False, **DATA_SOURCE_OPTIONS.get(name, {}))


def load_model(model_class: str):
    import torch
    from earth2studio.models import px

    torch.set_default_device("cuda")
    cls = getattr(px, model_class)
    package = cls.load_default_package()
    return cls.load_model(package)


class PlanError(ValueError):
    """A forecast plan, or an input it is built from, is missing or malformed."""


@dataclass(frozen=True)
class EnsembleSpec:
    """How an ensemble model is rolled out.

    Ensemble models (AIFS-ENS) carry their own initial-condition noise, so the
    spread comes from the model, not from perturbing the input — see run_rollout.
    The members are averaged to the ensemble mean downstream (the mean keeps the
    day×lat×lon schema the blend was trained on).
    """

    members: int
    batch_size: int


def ensemble_config(model_entry: dict) -> EnsembleSpec | None:
    """Ensemble settings from a registry entry, or None for deterministic models."""
    if not model_entry.get("ensemble"):
        return None
    members = int(_setting_or_default(model_entry, "nensemble", 8))
    # Members run in batches to bound VRAM — a global-resolution member is large,
    # so default to one at a time and let a model override it.
    batch_size = int(_setting_or_default(model_entry, "nensemble_batch", 1))
    if members < 1 or batch_size < 1:
        raise ValueError(
            f"nensemble and nensemble_batch must be at least 1, got {members}, {batch_size}"
        )
    return EnsembleSpec(members=members, batch_size=min(batch_size, members))


def _setting_or_default(model_entry: dict, key: str, default):
    """A registry setting, or the default when it is unset (an explicit 0 is
    kept, so it can be refused)."""
    value = model_entry.get(key)
    return default if value is None else value


def run_rollout(
    model, data, init_times: list[str], nsteps: int, io_backend, ensemble_spec: EnsembleSpec | None
):
    """Roll one model forward, writing to io_backend. Deterministic models use
    the single-trajectory workflow; ensemble models use earth2studio's ensemble
    workflow with a Zero perturbation (spread is the model's internal noise)."""
    if ensemble_spec is None:
        from earth2studio.run import deterministic

        deterministic(init_times, nsteps, model, data, io_backend)
        return
    from earth2studio.perturbation import Zero
    from earth2studio.run import ensemble

    ensemble(
        init_times,
        nsteps,
        ensemble_spec.members,
        model,
        data,
        io_backend,
        Zero(),
        batch_size=ensemble_spec.batch_size,
    )


def lead_steps(lead_hours: list[int], model_class: str) -> tuple[int, int]:
    step_hours = 12 if model_class == "GenCastMini" else 6
    return max(lead_hours) // step_hours, step_hours


# ---------------------------------------------------------------------------
# Season-long inference for live blend scoring.
#
# The blend's onset-detection pipeline expects one forecast *issued* every
# few days across a season (time dim) each with a multi-week lead trajectory
# (day dim) — see testdata/ethiopia/fuxi/2000.nc: time=26 issue dates x
# day=0..45. A single earth2studio run only gives one issue date with a
# short lead window, so this loops the model across the season-to-date on
# the same weekday cadence its historical archive was built on.
# ---------------------------------------------------------------------------


def season_issue_dates(
    season_start_month_day: str,
    init_weekdays: list[int],
    year: int,
    schedule_month_days: list[str] | None = None,
    *,
    today: dt.date,
    last_issue_month_day: str | None = None,
) -> list[dt.date]:
    """Issue dates in [season_start, min(today, last issue date)] for one
    season/model. With no last issue date the season runs to Dec 31; a last
    issue date before the start runs into the next year.

    The archives pin issue dates to fixed *calendar dates* (e.g. Apr 1, 4, 8),
    not weekdays — the weekday of a given issue date drifts year to year, so a
    weekday grid inferred from one year silently disagrees with another. When a
    source's month-day schedule (a list of ``MM-DD``) is known, reproduce those
    exact calendar dates: this lands a live rollout on the same seasonal
    positions the blend was trained on, and lets two regions whose schedules
    share calendar dates share cached trajectories.

    ``init_weekdays`` (Python numbering, Monday=0..Sunday=6) is the fallback for
    sources registered before a schedule was inferred.
    """
    start = _date_in(year, season_start_month_day)
    end = min(today, _season_end(year, season_start_month_day, last_issue_month_day))

    if schedule_month_days:
        dates = []
        for candidate_year in range(start.year, end.year + 1):
            for entry in schedule_month_days:
                try:
                    candidate = _date_in(candidate_year, entry)
                except ValueError:
                    continue  # e.g. 02-29 in a non-leap year — no such date this year
                if start <= candidate <= end:
                    dates.append(candidate)
        return sorted(dates)

    dates = []
    current = start
    while current <= end:
        if current.weekday() in init_weekdays:
            dates.append(current)
        current += dt.timedelta(days=1)
    return dates


def _season_end(year: int, start_month_day: str, last_month_day: str | None) -> dt.date:
    """The last issue date of the season starting in `year`: Dec 31 when it names
    none, and in the next year when it falls before the start."""
    if last_month_day is None:
        return dt.date(year, 12, 31)
    end_year = year + 1 if last_month_day < start_month_day else year
    try:
        return _date_in(end_year, last_month_day)
    except ValueError as exc:
        raise PlanError(
            f"The last issue date {last_month_day!r} is not a date in {end_year}"
        ) from exc


def _date_in(year: int, month_day: str) -> dt.date:
    month, day = (int(part) for part in month_day.split("-"))
    return dt.date(year, month, day)


# ---------------------------------------------------------------------------
# Season plan.
#
# Everything a season rollout needs is resolved once, at submission, into a
# frozen SeasonPlan stored in the job config: which registry model each blend
# member runs, how its archive was laid out, and the exact issue dates. The
# readiness gate, both runners, and both coverage markers read that one plan,
# so they cannot disagree, and nothing after submission consults the clock.
# ---------------------------------------------------------------------------


def _parse_weekdays(raw) -> tuple[int, ...]:
    parts = raw if isinstance(raw, list | tuple) else str(raw).split(",")
    try:
        weekdays = tuple(int(part) for part in parts)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"init_days must be weekdays 0-6, got {raw!r}") from exc
    if not weekdays or any(not 0 <= day <= 6 for day in weekdays):
        raise PlanError(f"init_days must be weekdays 0-6, got {raw!r}")
    return weekdays


def _parse_month_day(raw, what: str = "init_month_days entries") -> str:
    try:
        # 2000 is a leap year, so 02-29 is a valid schedule entry.
        return dt.datetime.strptime(f"2000-{raw}", "%Y-%m-%d").strftime("%m-%d")
    except (TypeError, ValueError) as exc:
        raise PlanError(f"{what} must be MM-DD, got {raw!r}") from exc


def _parse_season_start(raw, season: int, what: str = "The season start") -> str:
    month_day = _parse_month_day(raw, what)
    try:
        _date_in(season, month_day)
    except ValueError as exc:
        raise PlanError(f"{what} {raw!r} is not a date in {season}") from exc
    return month_day


@dataclass(frozen=True)
class Bounds:
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float

    @classmethod
    def parse(cls, raw: dict | None) -> Bounds | None:
        """None when absent. Partial bounds are refused: a global season has a
        different shape than the bounded archive the blend was trained on."""
        values = [(raw or {}).get(name) for name in ("lat_min", "lat_max", "lon_min", "lon_max")]
        if all(value is None for value in values):
            return None
        if any(value is None for value in values):
            raise PlanError(
                f"spatial_bounds needs lat_min, lat_max, lon_min and lon_max, got {raw!r}"
            )
        try:
            return cls(*(float(value) for value in values))
        except (TypeError, ValueError) as exc:
            raise PlanError(f"spatial_bounds must be numbers, got {raw!r}") from exc

    def to_dict(self) -> dict:
        return {
            "lat_min": self.lat_min,
            "lat_max": self.lat_max,
            "lon_min": self.lon_min,
            "lon_max": self.lon_max,
        }

    def cover(self, trajectory):
        """The part of the trajectory inside the bounds."""
        return select_lat_lon_bounds(trajectory, self)


@dataclass(frozen=True)
class GlobalGrid:
    """The model's whole native grid, on -180..180 longitudes."""

    def to_dict(self) -> None:
        return None

    def cover(self, trajectory):
        """The whole trajectory, its 0..360 longitudes relabelled -180..180: the
        convention bounded seasons and the map layer use."""
        return _select_box(trajectory, None, (-180.0, 180.0))


# The part of the world a member's season covers. A plan stores a global extent
# as `spatial_bounds: None`, which every earlier plan also meant.
Extent = Bounds | GlobalGrid


def parse_extent(raw: dict | None) -> Extent:
    return Bounds.parse(raw) or GlobalGrid()


_PLAIN_IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]+")


def _is_plain_identifier(name: str) -> bool:
    """Safe as one path segment: no separators, and not `.` or `..`."""
    return bool(_PLAIN_IDENTIFIER.fullmatch(name)) and bool(name.strip("."))


@dataclass(frozen=True)
class ForecastModel:
    """The registry model a blend member runs (server/config/forecast_models.yaml)."""

    registry_id: str
    earth2studio_class: str
    env: str
    ensemble: EnsembleSpec | None
    # The init sources that publish every field the model reads. earth2studio's
    # GFS source fills a field GFS doesn't publish with zeros and only logs a
    # warning, so a model started from a source missing its inputs still runs.
    # Not saved with a plan: a saved plan is a scored input, and runners check
    # plans against their own registry (refuse_init_sources_the_registry_rules_out).
    init_sources: tuple[str, ...] = tuple(INIT_SOURCES)
    # {init source: first issue date} for sources that began publishing a field
    # the model reads partway through their history. Not saved with a plan,
    # like init_sources.
    # Left out of the hash (a dict has none), so plans stay hashable.
    first_issue_dates: Mapping[str, dt.date] = field(default_factory=dict, hash=False)
    # What refusals call the model. Not saved with a plan, and left out of
    # equality so a parsed plan still equals the one it was saved from.
    display_name: str = field(default="", compare=False)

    def name_for(self, member: str) -> str:
        """What a refusal calls the member running this model."""
        return self.display_name or member

    def __post_init__(self) -> None:
        # The registry id is a trajectory-store path segment.
        if not _is_plain_identifier(self.registry_id):
            raise PlanError(f"Forecast model id {self.registry_id!r} isn't a plain identifier")
        if not self.init_sources or not set(self.init_sources) <= set(INIT_SOURCES):
            raise PlanError(
                f"Forecast model {self.registry_id!r} lists unusable init sources "
                f"{list(self.init_sources)}; known: {sorted(INIT_SOURCES)}"
            )
        if not set(self.first_issue_dates) <= set(self.init_sources):
            raise PlanError(
                f"Forecast model {self.registry_id!r} gives first issue dates for init "
                f"sources it doesn't list: {sorted(set(self.first_issue_dates) - set(self.init_sources))}"
            )

    @classmethod
    def parse(cls, entry: dict) -> ForecastModel:
        """From a registry entry, or from to_dict's output (the same shape)."""
        try:
            return cls(
                registry_id=str(entry["id"]),
                earth2studio_class=str(entry["earth2studio_class"]),
                env=str(entry.get("env") or "base"),
                ensemble=ensemble_config(entry),
                init_sources=tuple(
                    INIT_SOURCES if entry.get("init_sources") is None else entry["init_sources"]
                ),
                first_issue_dates=_parse_first_issue_dates(entry.get("first_issue_dates")),
                display_name=str(entry.get("display_name") or ""),
            )
        except PlanError:
            raise
        except KeyError as exc:
            raise PlanError(f"forecast model entry is missing {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise PlanError(
                f"forecast model {entry.get('id')!r} has unusable settings: {exc}"
            ) from exc

    def to_dict(self) -> dict:
        out = {
            "id": self.registry_id,
            "earth2studio_class": self.earth2studio_class,
            "env": self.env,
        }
        if self.ensemble is not None:
            out |= {
                "ensemble": True,
                "nensemble": self.ensemble.members,
                "nensemble_batch": self.ensemble.batch_size,
            }
        return out


def _parse_first_issue_dates(raw) -> dict[str, dt.date]:
    try:
        return {
            str(source): dt.date.fromisoformat(str(day)) for source, day in dict(raw or {}).items()
        }
    except (TypeError, ValueError) as exc:
        raise PlanError(
            f"first_issue_dates must map init sources to ISO dates, got {raw!r}"
        ) from exc


@dataclass(frozen=True)
class ArchiveLayout:
    """How a member's historical archive was built, from its data source's
    metadata. The live season must match it to score against the blend."""

    init_weekdays: tuple[int, ...]
    init_month_days: tuple[str, ...]
    # The archive's area; an archive without bounds was built global.
    extent: Extent

    @classmethod
    def parse(cls, metadata: dict) -> ArchiveLayout:
        return cls(
            init_weekdays=_parse_weekdays(metadata.get("init_days") or "0,3"),
            init_month_days=tuple(
                _parse_month_day(entry) for entry in metadata.get("init_month_days") or ()
            ),
            extent=parse_extent(metadata.get("spatial_bounds")),
        )


# Stored trajectories hold earth2studio's rainfall in metres; a season file holds
# millimetres whatever units the member's archive was uploaded in (the blend
# converts archives with their own unit_cvt and reads the live season as is).
ROLLOUT_MM_PER_UNIT = 1000.0


def _parse_unit_cvt(value) -> float:
    try:
        unit_cvt = float(value)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"unit_cvt must be a number, got {value!r}") from exc
    if not math.isfinite(unit_cvt):
        raise PlanError(f"unit_cvt must be finite, got {value!r}")
    return unit_cvt


@dataclass(frozen=True)
class ModelRun:
    """One blend member's season rollout."""

    member: str
    model: ForecastModel
    # Multiplier from the stored trajectory's rainfall to the season's millimetres.
    unit_cvt: float
    extent: Extent
    issue_dates: tuple[dt.date, ...]

    def __post_init__(self) -> None:
        # Member names become file and temp-dir names in the runners.
        if not _is_plain_identifier(self.member):
            raise PlanError(f"Member name {self.member!r} isn't a plain identifier")
        if not self.issue_dates:
            raise PlanError(
                f"No issue dates for {self.member} this season yet. Every model in a "
                "forecast needs at least one."
            )

    @classmethod
    def parse(cls, raw: dict) -> ModelRun:
        return cls(
            member=str(raw["member"]),
            model=ForecastModel.parse(raw["model"]),
            unit_cvt=_parse_unit_cvt(raw["unit_cvt"]),
            extent=parse_extent(raw.get("spatial_bounds")),
            issue_dates=tuple(dt.date.fromisoformat(d) for d in raw["issue_dates"]),
        )

    def to_dict(self) -> dict:
        return {
            "member": self.member,
            "model": self.model.to_dict(),
            "unit_cvt": self.unit_cvt,
            "spatial_bounds": self.extent.to_dict(),
            "issue_dates": [d.isoformat() for d in self.issue_dates],
        }


def _source_name(source_id: str) -> str:
    return INIT_SOURCES[source_id]["display_name"]


class UnsupportedInitSource(PlanError):
    """A member's model can't start from the init source a plan names.

    `problem` and `allowed` let each caller word the remedy for what it can
    change: a new forecast picks another source, a saved one must be re-created.
    """

    def __init__(self, member: str, init_source: str, allowed: tuple[str, ...]):
        self.problem = (
            f"{member} can't start from {_source_name(init_source)} data, which lacks "
            "fields its model needs."
        )
        self.allowed = " or ".join(_source_name(source_id) for source_id in allowed)
        super().__init__(f"{self.problem} Start the forecast from {self.allowed} instead.")


def refuse_unsupported_init_source(member: str, allowed: tuple[str, ...], init_source: str) -> None:
    if init_source not in allowed:
        raise UnsupportedInitSource(member, init_source, allowed)


def refuse_a_run_its_model_rules_out(run: ModelRun, model: ForecastModel, init_source: str) -> None:
    """Refuse a run whose model can't start from `init_source`, or not on every
    one of the run's issue dates."""
    refuse_unsupported_init_source(model.name_for(run.member), model.init_sources, init_source)
    first = model.first_issue_dates.get(init_source)
    earliest = min(run.issue_dates)
    if first is not None and earliest < first:
        raise IssueDatesBeforeInitData(model.name_for(run.member), init_source, first, earliest)


class IssueDatesBeforeInitData(PlanError):
    """A member's season starts before its init source published every field
    its model reads.

    `problem` and `member` let a caller that can't change the forecast (a saved
    one, a schedule) word its own remedy, as with UnsupportedInitSource.
    """

    def __init__(self, member: str, init_source: str, first: dt.date, earliest: dt.date):
        self.member = member
        self.problem = (
            f"{member} can't start from {_source_name(init_source)} data "
            f"before {_readable_date(first)}, when it began publishing every field the "
            f"model needs, and this forecast's issue dates start on {_readable_date(earliest)}."
        )
        super().__init__(
            f"{self.problem} Start the issue dates on {_readable_date(first)} or later, "
            f"or leave {member} out of this forecast."
        )


def _readable_date(day: dt.date) -> str:
    return f"{day.day} {day:%B %Y}"


def refuse_init_sources_the_registry_rules_out(plan: SeasonPlan, registry: dict) -> None:
    """Hold a parsed plan to the registry's init sources and their first issue
    dates. A saved plan carries neither (a plan queued before models listed
    them parses as "any source, any date"), so the registry bundled with the
    runner has the last word."""
    entries = {entry.get("id"): entry for entry in registry.get("models") or []}
    for run in plan.runs:
        entry = entries.get(run.model.registry_id) or {}
        model = replace(
            run.model,
            init_sources=tuple(entry.get("init_sources") or run.model.init_sources),
            first_issue_dates=_parse_first_issue_dates(entry.get("first_issue_dates")),
            display_name=str(entry.get("display_name") or run.model.display_name),
        )
        refuse_a_run_its_model_rules_out(run, model, plan.init_source)


@dataclass(frozen=True)
class SeasonPlan:
    """Every member's season rollout for one forecast job, frozen at submission."""

    season: int
    init_source: str
    lead_day: int
    runs: tuple[ModelRun, ...]

    def __post_init__(self) -> None:
        if self.init_source not in INIT_SOURCES:
            raise PlanError(f"Unknown init source {self.init_source!r}")
        if not self.runs:
            raise PlanError("A season plan needs at least one model run")
        members = [run.member for run in self.runs]
        if len(set(members)) != len(members):
            raise PlanError(f"A season plan lists a member twice: {members}")
        if self.lead_day < 1:
            raise PlanError(f"lead_day must be at least 1, got {self.lead_day}")
        for run in self.runs:
            refuse_a_run_its_model_rules_out(run, run.model, self.init_source)

    @classmethod
    def parse(cls, raw) -> SeasonPlan:
        if not isinstance(raw, dict):
            raise PlanError(
                "The job config has no season plan: it was queued before season plans "
                "existed. Submit the forecast again."
            )
        try:
            return cls(
                season=int(raw["season"]),
                init_source=str(raw["init_source"]),
                lead_day=int(raw["lead_day"]),
                runs=tuple(ModelRun.parse(run) for run in raw["runs"]),
            )
        except PlanError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise PlanError(f"Malformed season plan: {exc!r}") from exc

    def to_dict(self) -> dict:
        return {
            "season": self.season,
            "init_source": self.init_source,
            "lead_day": self.lead_day,
            "runs": [run.to_dict() for run in self.runs],
        }

    def run(self, member: str) -> ModelRun:
        for run in self.runs:
            if run.member == member:
                return run
        raise PlanError(f"The season plan has no run for {member!r}")

    def key(self, run: ModelRun) -> TrajectoryKey:
        return TrajectoryKey(run.model.registry_id, self.init_source, self.lead_day)

    def dates_by_key(self) -> dict[TrajectoryKey, tuple[dt.date, ...]]:
        """Every issue date each store key needs. Members whose archives link to
        the same registry model share a key, so their dates are rolled out once."""
        dates: dict[TrajectoryKey, set[dt.date]] = {}
        for run in self.runs:
            dates.setdefault(self.key(run), set()).update(run.issue_dates)
        return {key: tuple(sorted(key_dates)) for key, key_dates in dates.items()}

    def runs_for(self, key: TrajectoryKey) -> list[ModelRun]:
        """The members whose trajectories are stored under `key`."""
        return [run for run in self.runs if self.key(run) == key]

    def covered_dates(self) -> dict[str, list[str]]:
        """Issue dates each member's rollout covers: what the readiness gate
        checks and what the coverage markers record."""
        return {run.member: [d.isoformat() for d in run.issue_dates] for run in self.runs}


def plan_season(
    members: Mapping[str, tuple[ForecastModel, ArchiveLayout]],
    *,
    season: int,
    season_start_month_day: str,
    init_source: str,
    today: dt.date,
    last_issue_month_day: str | None = None,
    max_issue_dates: int | None = None,
    first_issue_date: dt.date | None = None,
    last_issue_date: dt.date | None = None,
    lead_day: int = CANONICAL_LEAD_DAY,
    extent: Extent | None = None,
) -> SeasonPlan:
    """Resolve each member's season rollout. Pure: the clock is `today`.

    Issue dates run from the season start to `today`, capped at the season's
    last issue date. The start and last issue date are a season window's
    month-days; this module stays free of the server's models because Modal
    containers load it alone.

    Every member rolls out on the union of the archives' calendar schedules.
    The blend inner-joins members on issue date, so two archives built on
    different calendars (e.g. FuXi's twice-weekly grid vs AIFS-single-v2's
    1st/7th/9th/... grid) would otherwise leave only their few shared dates; the
    climatology grid is daily, so any date within the season scores. When no
    archive has a schedule, each member keeps its weekday fallback.

    `first_issue_date` and `last_issue_date` keep the dates between them, and
    must fall inside the season. Left unset, the first issue date is where
    every member's init data begins (init_data_start_in_season), so a model
    whose source began publishing its fields partway through starts there.
    `max_issue_dates` then keeps only the most recent N dates — a smoke-test
    knob, as is a `lead_day` shorter than the canonical horizon.

    `extent`, when given, is the area every member's season covers; otherwise
    each member covers its archive's bounds (a blend's training area).
    """
    if max_issue_dates is not None and max_issue_dates < 1:
        raise PlanError(f"max_issue_dates must be at least 1, got {max_issue_dates}")
    season_start = _parse_season_start(season_start_month_day, season)
    last_issue = (
        _parse_season_start(last_issue_month_day, season, "The last issue date")
        if last_issue_month_day is not None
        else None
    )
    season_first = _date_in(season, season_start)
    season_end = _season_end(season, season_start, last_issue)
    season_last = season_end if last_issue is not None else None
    if first_issue_date is None:
        start = init_data_start_in_season(
            ((member, model) for member, (model, _) in members.items()),
            init_source,
            season_first,
            season_end,
        )
        first_issue_date = start.date if start else None
    issue_range = IssueDateRange.inside_season(
        first_issue_date, last_issue_date, season_first, season_last
    )
    shared_month_days = sorted(
        {entry for _, layout in members.values() for entry in layout.init_month_days}
    )
    runs = []
    for member, (model, layout) in members.items():
        dates = season_issue_dates(
            season_start,
            list(layout.init_weekdays),
            season,
            shared_month_days or None,
            today=today,
            last_issue_month_day=last_issue,
        )
        kept = issue_range.keep(dates)
        if dates and not kept:
            raise PlanError(f"no issue dates fall {issue_range.described()} so far this season.")
        dates = kept
        if max_issue_dates is not None:
            dates = dates[-max_issue_dates:]
        runs.append(
            ModelRun(member, model, ROLLOUT_MM_PER_UNIT, extent or layout.extent, tuple(dates))
        )
    return SeasonPlan(season, init_source, lead_day, tuple(runs))


@dataclass(frozen=True)
class InitDataStart:
    """The first issue date a model's init source carries every field it reads."""

    model: str
    date: dt.date


def init_data_start_in_season(
    models: Iterable[tuple[str, ForecastModel]],
    init_source: str,
    season_first: dt.date,
    season_last: dt.date,
) -> InitDataStart | None:
    """Where the latest-starting model's init data begins, when that is after
    the season starts and not after it ends; None when every model can start
    with the season, or none can start in it at all (which planning refuses)."""
    starts = [
        InitDataStart(model.name_for(member), model.first_issue_dates[init_source])
        for member, model in models
        if init_source in model.first_issue_dates
    ]
    latest = max(starts, key=lambda start: start.date, default=None)
    if latest is None or not season_first < latest.date <= season_last:
        return None
    return latest


@dataclass(frozen=True)
class IssueDateRange:
    """The part of a season a forecast covers; an open end runs to the season's own."""

    first: dt.date | None = None
    last: dt.date | None = None

    @classmethod
    def inside_season(
        cls,
        first: dt.date | None,
        last: dt.date | None,
        season_start: dt.date,
        season_last: dt.date | None,
    ) -> IssueDateRange:
        """The range, refused when it reaches outside the season. Its order is
        checked where a request is parsed (ForecastParams)."""
        season = (
            f"this season runs from {_readable_date(season_start)} to {_readable_date(season_last)}"
            if season_last is not None
            else f"this season starts on {_readable_date(season_start)}"
        )
        for label, day in (("first", first), ("last", last)):
            if day is None:
                continue
            if day < season_start or (season_last is not None and day > season_last):
                raise PlanError(
                    f"the {label} issue date, {_readable_date(day)}, is outside the season: "
                    f"{season}."
                )
        return cls(first, last)

    def keep(self, dates: list[dt.date]) -> list[dt.date]:
        return [
            day
            for day in dates
            if (self.first is None or day >= self.first) and (self.last is None or day <= self.last)
        ]

    def described(self) -> str:
        if self.first and self.last:
            return f"between {_readable_date(self.first)} and {_readable_date(self.last)}"
        if self.first:
            return f"on or after {_readable_date(self.first)}"
        return f"on or before {_readable_date(self.last)}"


def _daily_precip_trajectory(
    model,
    data,
    issue_date: dt.date,
    max_lead_day: int,
    step_hours: int,
    scratch_root: Path,
    ensemble_spec: EnsembleSpec | None,
):
    """Run one issue date out to max_lead_day and reduce to one daily precip
    total per lead day (ROMP's `day` dimension), at the model's native grid.
    Ensemble models are reduced to the ensemble mean (see run_rollout).
    """
    import shutil

    import dask
    import numpy as np
    import xarray as xr
    from earth2studio.io import ZarrBackend

    nsteps = (max_lead_day * 24) // step_hours
    zarr_path = scratch_root / f"{issue_date.isoformat()}.zarr"
    io_backend = ZarrBackend(str(zarr_path))
    t0 = time.perf_counter()
    run_rollout(
        model,
        data,
        [issue_date.strftime("%Y-%m-%dT%H:%M:%S")],
        nsteps,
        io_backend,
        ensemble_spec,
    )
    print(f"    rollout done in {time.perf_counter() - t0:.1f}s", flush=True)
    t0 = time.perf_counter()

    # Open lazily — do NOT call .load() on the full dataset. At global
    # resolution a model like AIFS/FuXi writes 10-20 GB across all pressure
    # levels and variables; loading everything before selecting tp causes OOM
    # after just a few rollouts. Instead, select tp lazily and .compute() one
    # day's sum at a time so peak memory per rollout is ~tp-only.
    # dask's default threaded scheduler starts a module-global pool that is
    # only shut down at interpreter exit, so Modal containers linger on its
    # threads after the rollout returns. Reducing tp is light; one thread does.
    # Closing the store releases its file handles before the rmtree below.
    with (
        dask.config.set(scheduler="single-threaded"),
        xr.open_zarr(zarr_path) as dataset,
    ):
        tp = select_variable(dataset, "tp")
        # Ensemble models write a member dim; average to the ensemble mean before
        # reducing (kept lazy, so peak memory stays ~one member). Mean and per-day
        # sum commute, so meaning first gives the same daily totals.
        if "ensemble" in tp.dims:
            tp = tp.mean("ensemble")
        tp = tp.squeeze()
        lat_name, lon_name = lat_lon_names(tp)
        # The caller (season_slice) converts the model's native metres to the
        # mm/day convention ROMP/blending expect.
        # ponytail: native model grid, not reprojected to match the historical
        # archive's exact lat/lon cells — the blend joins by rounded lat/lon id,
        # so close-enough grids still join, just not cell-for-cell identical.
        # Upgrade: regrid to the archived source's exact grid if join quality
        # against historical years turns out to matter.
        lead_hours_coord = (tp["lead_time"].values / np.timedelta64(1, "h")).astype(int)
        daily_totals = []
        for lead_day in range(max_lead_day + 1):
            day_start = lead_day * 24
            day_end = day_start + 24
            mask = (lead_hours_coord >= day_start) & (lead_hours_coord < day_end)
            if not mask.any():
                daily_totals.append(xr.full_like(tp.isel(lead_time=0), np.nan).compute())
                continue
            window = tp.isel(lead_time=np.where(mask)[0])
            # tp06/tp12 are period accumulations (precip since the *previous*
            # step, resetting every step), not cumulative-since-init — so a
            # day's total is the sum of the steps inside it, not a diff across
            # days.
            daily_totals.append(window.sum(dim="lead_time").compute())

    del tp
    print(f"    zarr reduce done in {time.perf_counter() - t0:.1f}s", flush=True)
    shutil.rmtree(zarr_path, ignore_errors=True)

    stacked = xr.concat(daily_totals, dim="day")
    stacked = stacked.assign_coords(day=list(range(max_lead_day + 1)))
    per_day = stacked.clip(min=0)
    result = per_day.transpose("day", lat_name, lon_name)
    return result


def select_lat_lon_bounds(data_array, bounds: Bounds):
    """The part of a trajectory inside the bounds, with its longitudes relabelled
    into the bounds' convention: a 0..360 trajectory cropped to a -180..180 box
    comes back -180..180, so it lines up with the archive the box came from."""
    return _select_box(
        data_array, (bounds.lat_min, bounds.lat_max), (bounds.lon_min, bounds.lon_max)
    )


def _select_box(data_array, lat: tuple[float, float] | None, lon: tuple[float, float]):
    from ai_almanac_tools.bbox import BBox

    lat_name, lon_name = lat_lon_names(data_array)
    return BBox.parse(lat, lon).select(data_array, lat=lat_name, lon=lon_name)


_gcs_client_singleton: Any = None


def _split_gs_uri(uri: str) -> tuple[str, str]:
    """Split gs://bucket/some/key into ("bucket", "some/key")."""
    without = uri[len("gs://") :] if uri.startswith("gs://") else uri
    bucket, _, key = without.partition("/")
    return bucket, key


def use_gcs_client(client) -> None:
    """Set the worker's authenticated client before any concurrent store reads."""
    global _gcs_client_singleton
    _gcs_client_singleton = client


def _gcs_client():
    """One shared google-cloud-storage client.

    Uses the synchronous google-cloud-storage client on purpose rather than
    gcsfs: gcsfs runs a background asyncio loop with aiohttp sessions and DNS
    resolver threads that are never torn down, so a mostly-cached season (many
    quick reads, little GPU time) returns with those threads still alive and
    Modal cannot shut the container down — it retries the whole loop instead.
    """
    global _gcs_client_singleton
    from google.cloud import storage

    if _gcs_client_singleton is None:
        _gcs_client_singleton = storage.Client()
    return _gcs_client_singleton


def _gcs_blob(gs_uri: str):
    bucket_name, key = _split_gs_uri(gs_uri)
    return _gcs_client().bucket(bucket_name).blob(key)


# ---------------------------------------------------------------------------
# Trajectory store.
#
# A rollout initialized from a past date is deterministic (fixed weights,
# archived init conditions), so its reduced trajectory never changes — store it
# and every later forecast job skips that GPU run. Stored at the model's native
# grid and units (unit_cvt/bounds are applied at assembly), so one entry serves
# any blend using the model.
#
# The store root may be a local directory or a gs:// URI.
# ---------------------------------------------------------------------------

_TRAJECTORY_ENCODING = {"tp": {"zlib": True, "complevel": 1}}


@dataclass(frozen=True)
class TrajectoryKey:
    """Which stored trajectories a rollout produces and a season reads.

    Hardened per D4: the init source (a GFS rollout is a different asset than
    the same date from IFS), a reduction/schema version so bumps invalidate
    stale entries, and the rollout horizon. Real forecasts always use the
    canonical 45-day horizon; a shorter one exists only for smoke tests and
    lands under its own `lead{N}d` prefix, so it can never be served as a
    full-length trajectory.
    """

    model_id: str
    init_source: str
    lead_day: int = CANONICAL_LEAD_DAY

    def __post_init__(self) -> None:
        if self.lead_day < 1:
            raise ValueError(f"lead_day must be at least 1, got {self.lead_day}")

    def prefix(self, store: Path | str) -> str:
        return (
            f"{str(store).rstrip('/')}/{self.model_id}/{self.init_source}"
            f"/v{trajectory_cache_version(self.model_id, self.init_source)}/lead{self.lead_day}d"
        )

    def uri(self, store: Path | str, issue_date: dt.date) -> str:
        return f"{self.prefix(store)}/{issue_date.isoformat()}.nc"


def _issue_date_from_name(name: str) -> dt.date | None:
    stem = name.rsplit("/", 1)[-1].removesuffix(".nc")
    try:
        return dt.date.fromisoformat(stem)
    except ValueError:
        return None


def stored_issue_dates(store: Path | str, key: TrajectoryKey) -> set[dt.date]:
    """Issue dates the store already holds for a key, from a single listing of
    its prefix rather than one lookup per date."""
    prefix = key.prefix(store)
    if prefix.startswith("gs://"):
        bucket, blob_prefix = _split_gs_uri(prefix)
        names = [b.name for b in _gcs_client().list_blobs(bucket, prefix=f"{blob_prefix}/")]
    else:
        names = [path.name for path in Path(prefix).glob("*.nc")]
    return {date for date in map(_issue_date_from_name, names) if date is not None}


def unstored_issue_dates(
    store: Path | str, key: TrajectoryKey, issue_dates: list[dt.date]
) -> list[dt.date]:
    """The issue dates that still need a GPU rollout, in their original order."""
    stored = stored_issue_dates(store, key)
    return [date for date in issue_dates if date not in stored]


def stored_trajectory_file(
    store: Path | str,
    key: TrajectoryKey,
    issue_date: dt.date,
    downloads: Path,
    *,
    prefer: Callable[[str, Path], bool] | None = None,
) -> Path:
    """A local file holding a stored trajectory: the store's own file, or for a
    gs:// store a download of it into `downloads`."""
    uri = key.uri(store, issue_date)
    if not uri.startswith("gs://"):
        return Path(uri)
    local_path = downloads / f"{issue_date.isoformat()}.nc"
    if not prefer or not prefer(uri, local_path):
        _gcs_blob(uri).download_to_filename(str(local_path))
    return local_path


def open_trajectory(path: Path):
    """Open a stored trajectory lazily: indexing it reads only the chunks it needs."""
    import xarray as xr

    return xr.open_dataarray(path, engine="h5netcdf")


def read_stored_trajectory(store: Path | str, key: TrajectoryKey, issue_date: dt.date):
    with tempfile.TemporaryDirectory(prefix="trajectory-") as tmp:
        path = stored_trajectory_file(store, key, issue_date, Path(tmp))
        with open_trajectory(path) as da:
            return da.load()


def write_stored_trajectory(
    store: Path | str, key: TrajectoryKey, issue_date: dt.date, trajectory
) -> None:
    import uuid

    uri = key.uri(store, issue_date)
    if uri.startswith("gs://"):
        # ponytail: no eviction — a season accumulates at most ~50 entries per
        # model; add cleanup if the bucket grows unbounded at season boundaries.
        with tempfile.TemporaryDirectory(prefix="trajectory-") as tmp:
            local_path = Path(tmp) / "trajectory.nc"
            trajectory.rename("tp").to_netcdf(local_path, encoding=_TRAJECTORY_ENCODING)
            _gcs_blob(uri).upload_from_filename(str(local_path))
        return
    # Atomic rename so a concurrent reader never sees a partial file.
    target = Path(uri)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    trajectory.rename("tp").to_netcdf(tmp_path, encoding=_TRAJECTORY_ENCODING)
    os.replace(tmp_path, target)


# ---------------------------------------------------------------------------
# Season rollouts (GPU) and assembly (CPU).
#
# Split so the GPU only ever runs rollouts: the caller sweeps the store once
# (unstored_issue_dates), rolls out just the missing dates, then assembles the
# season from the store. Modal sweeps and assembles on CPU and spreads the
# missing dates over parallel GPU containers (chunk_rollouts); the local runner
# rolls them out in one process.
# ---------------------------------------------------------------------------


def _request_key(time, variable) -> tuple:
    import numpy as np

    times = np.atleast_1d(np.asarray(time, dtype="datetime64[ns]"))
    return tuple(times.astype("int64").tolist()), tuple(str(v) for v in np.atleast_1d(variable))


class PrefetchingSource:
    """earth2studio data source that fetches known requests ahead of time on a
    background thread, so the next issue date's init conditions download while
    the current one rolls out on the GPU.

    Every fetch — prefetched or not — runs on the one worker thread: an
    earth2studio source is not safe to call concurrently (an uncached GFS
    deletes its temp download directory after each call).
    """

    def __init__(self, source):
        from concurrent.futures import ThreadPoolExecutor

        self._source = source
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="init-prefetch")
        self._pending: dict[tuple, Any] = {}

    def prefetch(self, requests: list[tuple]) -> None:
        for when, variable in requests:
            key = _request_key(when, variable)
            if key not in self._pending:
                self._pending[key] = self._executor.submit(self._source, when, variable)

    def discard(self, requests: list[tuple]) -> int:
        """Drop prefetched requests that were never consumed; returns how many.
        A non-zero count means the rollout asked for something else, so the
        prefetch is not saving anything for this model."""
        dropped = [self._pending.pop(_request_key(t, v), None) for t, v in requests]
        for future in dropped:
            if future is not None:
                future.cancel()
        return sum(future is not None for future in dropped)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._pending.clear()

    def __call__(self, time, variable):
        future = self._pending.pop(_request_key(time, variable), None)
        if future is None:
            future = self._executor.submit(self._source, time, variable)
        return future.result()


def failure_reason(exc: BaseException) -> str:
    """An exception's message, or its type when it has none (a download
    timeout raises a bare FSTimeoutError)."""
    return str(exc) or type(exc).__name__


def init_requests(model, issue_date: dt.date) -> list[tuple]:
    """The (time, variable) calls earth2studio's workflows make to a data source
    to initialize `model` at `issue_date` — one per input lead time (see
    earth2studio.data.fetch_data)."""
    import numpy as np

    signature = model.input_coords()
    variables = signature.coords["variable"].values
    init_time = np.datetime64(issue_date, "ns")
    return [
        (np.array([init_time + lead], dtype="datetime64[ns]"), variables)
        for lead in signature.coords["lead_time"].values
    ]


class ImplausibleRainfall(RuntimeError):
    """A rollout's rainfall can't be real weather, so it must not be stored."""


# Real daily rain is highly skewed: the wettest 1% of cells get tens to
# hundreds of times the median. A model fed broken inputs instead drizzles
# about the same amount everywhere, deserts included.
_UNIFORM_RAIN_SPREAD = 5.0
# Day-1 rain from two issue dates days apart shares climatology (the ITCZ, the
# monsoon) but not weather, so the fields correlate weakly. A model that ignores
# its initial state produces nearly the same field from every date.
_SAME_RAIN_CORRELATION = 0.9
# The threshold was measured on issue dates 3-4 days apart; closer dates share
# more of their day-1 weather, so they are not compared.
_MIN_DAYS_APART_TO_COMPARE = 3


def day_one_rain(trajectory):
    """The first full model day of a trajectory, as a flat array of cells."""
    import numpy as np

    return np.asarray(trajectory.sel(day=1).values, dtype="float64").ravel()


def rain_is_uniform(day_one) -> bool:
    """Whether a day's rain is near-uniform in space: the wettest 1% of cells
    get no more than a few times the median cell (an all-dry day counts)."""
    import numpy as np

    cells = day_one[np.isfinite(day_one)]
    if cells.size == 0:
        return True
    median, wettest = np.quantile(cells, [0.5, 0.99])
    return bool(wettest <= _UNIFORM_RAIN_SPREAD * median)


def rain_ignores_issue_date(day_one, other_day_one) -> bool:
    """Whether two issue dates' day-1 rain is nearly the same field."""
    import numpy as np

    both = np.isfinite(day_one) & np.isfinite(other_day_one)
    a, b = day_one[both], other_day_one[both]
    if a.std() == 0 or b.std() == 0:
        return bool(np.array_equal(a, b))
    return bool(np.corrcoef(a, b)[0, 1] >= _SAME_RAIN_CORRELATION)


def check_rain_is_plausible(day_one) -> None:
    """Refuse a rollout whose day-1 rain is missing or spatially uniform — the
    sign of a model fed broken inputs."""
    if rain_is_uniform(day_one):
        raise ImplausibleRainfall(
            "Day-1 rain is missing or nearly uniform worldwide; the model's inputs "
            "are likely broken"
        )


def check_rain_follows_issue_date(reference, issue_date: dt.date, day_one):
    """Refuse day-1 rain that barely differs from the reference issue date's —
    a model ignoring its initial state. `reference` is an (issue date, day-1
    rain) pair or None; returns the reference for the next, later date. Dates
    too close to the reference are passed over, keeping the reference."""
    if reference is None:
        return issue_date, day_one
    reference_date, reference_day_one = reference
    if abs((issue_date - reference_date).days) < _MIN_DAYS_APART_TO_COMPARE:
        return reference
    if rain_ignores_issue_date(day_one, reference_day_one):
        raise ImplausibleRainfall(
            f"Day-1 rain for {issue_date} barely differs from {reference_date}'s; the "
            "model is likely ignoring its initial state"
        )
    return issue_date, day_one


def roll_out_issue_dates(
    run: ModelRun,
    key: TrajectoryKey,
    issue_dates: list[dt.date],
    scratch_root: Path,
    store: Path | str,
) -> None:
    """Roll one member's model out to the key's horizon for each issue date and
    write each trajectory to the store as soon as it finishes, so a run that
    fails partway keeps the dates it paid for (a Volume-backed store also needs
    the caller's commit, which a hard kill skips)."""
    if not issue_dates:
        return
    model_class = run.model.earth2studio_class
    _, step_hours = lead_steps([key.lead_day * 24], model_class)
    scratch_root.mkdir(parents=True, exist_ok=True)
    print(
        f"==> Rolling out {len(issue_dates)} issue date(s) "
        f"({issue_dates[0]}..{issue_dates[-1]}), {(key.lead_day * 24) // step_hours} "
        f"steps ({step_hours}h each) per issue date",
        flush=True,
    )
    model = load_model(model_class)
    data = PrefetchingSource(resolve_data_source(key.init_source))
    predicted = _predicted_init_requests(model, issue_dates)
    unused_prefetches = 0
    reference = None
    try:
        for i, issue_date in enumerate(issue_dates):
            for upcoming in issue_dates[i : i + 2]:
                data.prefetch(predicted.get(upcoming, []))
            t0 = time.perf_counter()
            print(f"  [{i + 1}/{len(issue_dates)}] issue date {issue_date}", flush=True)
            try:
                trajectory = _daily_precip_trajectory(
                    model,
                    data,
                    issue_date,
                    key.lead_day,
                    step_hours,
                    scratch_root,
                    run.model.ensemble,
                )
                day_one = day_one_rain(trajectory)
                check_rain_is_plausible(day_one)
                reference = check_rain_follows_issue_date(reference, issue_date, day_one)
                write_stored_trajectory(store, key, issue_date, trajectory)
            except Exception as exc:
                # The chunk's caller logs only the message; name the date in it.
                raise RuntimeError(
                    f"Issue date {issue_date} failed: {failure_reason(exc)}"
                ) from exc
            if data.discard(predicted.get(issue_date, [])):
                unused_prefetches += 1
                print("    warning: prefetched init data went unused", flush=True)
            print(f"  [{i + 1}/{len(issue_dates)}] done in {time.perf_counter() - t0:.1f}s")
            del trajectory
            gc.collect()
    finally:
        data.close()
    # A miss means the model asks earth2studio for different init data than
    # init_requests predicts: results are unaffected, but the GPU waits on the
    # download for that date.
    if predicted:
        served = len(issue_dates) - unused_prefetches
        print(f"==> Prefetched init data served {served}/{len(issue_dates)} issue date(s)")


def _predicted_init_requests(model, issue_dates: list[dt.date]) -> dict[dt.date, list[tuple]]:
    """Each date's predicted init-data requests, or {} when the model's inputs
    can't be predicted. Prefetching only saves GPU time, so a model it can't
    predict rolls out without it rather than failing."""
    try:
        return {issue_date: init_requests(model, issue_date) for issue_date in issue_dates}
    except Exception as exc:  # noqa: BLE001
        print(f"==> Not prefetching init data: {exc!r}", flush=True)
        return {}


# How a season's missing issue dates are rolled out, shared by the Modal app
# (which runs them) and the server (which estimates their cost). Each GPU
# container pays one model load (~1-2 min) for its chunk, so a few dates keeps
# that small against the rollout itself.
DATES_PER_ROLLOUT = 4
# Most GPU containers one rollout function (one image) runs at once, shared by
# every forecast job running concurrently.
MAX_PARALLEL_ROLLOUTS = 12
# Rough GPU time for one issue date rolled out to the canonical 45-day horizon.
# An ensemble date is a rollout per member: a cold ensemble season of ~45 dates
# runs in ~4 rounds of ~1.5 h on MAX_PARALLEL_ROLLOUTS containers.
ROLLOUT_MINUTES_PER_ISSUE_DATE = 12
ENSEMBLE_ROLLOUT_MINUTES_PER_ISSUE_DATE = 90


@dataclass(frozen=True)
class RolloutEstimate:
    """Rough cost of rolling out one model's missing issue dates."""

    issue_dates: int
    containers: int
    gpu_minutes: int
    # Best case: every container starts at once. Other jobs' chunks share the
    # MAX_PARALLEL_ROLLOUTS ceiling, so a busy queue takes longer.
    wall_minutes: int


def estimate_rollout(missing_dates: int, *, ensemble: bool) -> RolloutEstimate:
    """The GPU containers and time `missing_dates` issue dates take, split the
    way chunk_rollouts splits them."""
    per_chunk = 1 if ensemble else DATES_PER_ROLLOUT
    minutes_per_date = (
        ENSEMBLE_ROLLOUT_MINUTES_PER_ISSUE_DATE if ensemble else ROLLOUT_MINUTES_PER_ISSUE_DATE
    )
    containers = math.ceil(missing_dates / per_chunk)
    rounds = math.ceil(containers / MAX_PARALLEL_ROLLOUTS)
    chunk_minutes = min(per_chunk, missing_dates) * minutes_per_date
    return RolloutEstimate(
        issue_dates=missing_dates,
        containers=containers,
        gpu_minutes=missing_dates * minutes_per_date,
        wall_minutes=rounds * chunk_minutes,
    )


@dataclass(frozen=True)
class RolloutChunk:
    """One GPU container's share of a season: some issue dates of one store
    key, rolled out with `member`'s model (any member using that key)."""

    member: str
    issue_dates: tuple[dt.date, ...]


def chunk_rollouts(
    plan: SeasonPlan,
    missing_by_key: Mapping[TrajectoryKey, list[dt.date]],
    dates_per_chunk: int,
) -> list[RolloutChunk]:
    """Split each store key's missing dates into chunks that roll out in
    parallel, one GPU container each. Every issue date is an independent
    rollout, so only the per-container model load is repeated.

    Ensemble models get one date per chunk: each date is already a rollout per
    member, so a few dates would outlast a container's timeout.
    """
    if dates_per_chunk < 1:
        raise ValueError(f"dates_per_chunk must be at least 1, got {dates_per_chunk}")
    chunks = []
    for key, missing in missing_by_key.items():
        lead_run = plan.runs_for(key)[0]
        size = 1 if lead_run.model.ensemble else dates_per_chunk
        for start in range(0, len(missing), size):
            chunks.append(RolloutChunk(lead_run.member, tuple(missing[start : start + size])))
    return chunks


# Stored trajectories downloaded at once during assembly. Each is a global
# native-grid file (~130 MB at 0.25 deg) read over one HTTP stream, so one at a
# time leaves the container waiting on the network; this many in flight also
# caps the scratch disk they hold.
ASSEMBLY_DOWNLOADS = 8


def _map_ahead(pool, fn, items, ahead: int):
    """Like pool.map, in order, but with at most `ahead` calls in flight or
    finished and unconsumed, so finished downloads can't pile up on disk."""
    pending: deque = deque()
    for item in items:
        pending.append(pool.submit(fn, item))
        if len(pending) >= ahead:
            yield pending.popleft().result()
    while pending:
        yield pending.popleft().result()


def season_slice(trajectory, issue_date: dt.date, run: ModelRun):
    """One issue date's slice of the season: the stored trajectory over the
    run's extent, in millimetres. Cropping first means a lazily opened
    trajectory only ever reads and converts the region."""
    import numpy as np

    return run.extent.cover(trajectory).assign_coords(time=np.datetime64(issue_date)) * run.unit_cvt


def _check_stored_rain_follows_issue_date(store, key, reference, issue_date, day_one):
    """check_rain_follows_issue_date for trajectories already in the store,
    which every later season would keep reading: the error says which stored
    trajectories to retire."""
    try:
        return check_rain_follows_issue_date(reference, issue_date, day_one)
    except ImplausibleRainfall as exc:
        raise ImplausibleRainfall(
            f"{exc}. The trajectories stored under {key.prefix(store)} are likely wrong; "
            "bump their version in TRAJECTORY_CACHE_VERSION_BUMPS to roll them out again."
        ) from exc


def assemble_season_netcdf(
    store: Path | str,
    key: TrajectoryKey,
    run: ModelRun,
    scratch_root: Path,
    out_path: Path,
    *,
    prefer: Callable[[str, Path], bool] | None = None,
) -> Path:
    """Write out_path as a NetCDF matching the historical `{year}.nc` schema
    (time x day x lat x lon, variable tp) from the run's stored trajectories,
    applying its archive's unit conversion and extent. Each issue date is
    written in place as it is read, so memory holds one trajectory at a time
    whatever the extent."""
    downloads = scratch_root / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def fetch(issue_date: dt.date) -> Path:
        return stored_trajectory_file(store, key, issue_date, downloads, prefer=prefer)

    # Only the downloads run on threads: HDF5 isn't thread-safe, so every
    # decode and write stays on this one.
    started = time.perf_counter()
    # A rollout chunk only compares the dates it rolled out itself, and an
    # ensemble chunk holds one date, so the whole season is compared here.
    reference = None
    with ThreadPoolExecutor(ASSEMBLY_DOWNLOADS) as pool, ExitStack() as season:
        write_slice = None
        fetched = _map_ahead(pool, fetch, run.issue_dates, ASSEMBLY_DOWNLOADS)
        for i, (issue_date, path) in enumerate(zip(run.issue_dates, fetched, strict=True)):
            with open_trajectory(path) as trajectory:
                reference = _check_stored_rain_follows_issue_date(
                    store, key, reference, issue_date, day_one_rain(trajectory)
                )
                sliced = season_slice(trajectory, issue_date, run)
                if write_slice is None:
                    write_slice = season.enter_context(
                        season_netcdf(out_path, sliced, run.issue_dates)
                    )
                write_slice(i, sliced)
            if path.parent == downloads:
                path.unlink()
            print(
                f"==> [{run.member}] {issue_date.isoformat()} assembled "
                f"({i + 1}/{len(run.issue_dates)}, {time.perf_counter() - started:.0f}s)",
                flush=True,
            )
    return out_path


# Chunks hold one issue date's every lead day over a map-store tile, so reading
# one issue (map stores) or one region (scoring) touches only its own chunks.
_SEASON_TILE = 256
_SEASON_COMPLEVEL = 1


@contextmanager
def season_netcdf(out_path: Path, first_slice, issue_dates: tuple[dt.date, ...]):
    """A season file shaped like `first_slice` (day x lat x lon) over every issue
    date, yielding `write(i, slice)` to fill issue date i in place."""
    import h5netcdf.legacyapi as netcdf
    import numpy as np

    lat, lon = lat_lon_names(first_slice)
    dims = ("day", lat, lon)
    with netcdf.Dataset(out_path, "w") as ds:
        ds.createDimension("time", len(issue_dates))
        for name in dims:
            ds.createDimension(name, first_slice.sizes[name])
            axis = ds.createVariable(name, first_slice[name].dtype, (name,))
            axis[:] = first_slice[name].values
            axis.attrs.update(first_slice[name].attrs)
        times = ds.createVariable("time", "i8", ("time",))
        times.attrs.update({"units": "days since 1970-01-01", "calendar": "proleptic_gregorian"})
        times[:] = np.array(issue_dates, dtype="datetime64[D]").astype("int64")
        sizes = [first_slice.sizes[name] for name in dims]
        tp = ds.createVariable(
            "tp",
            first_slice.dtype,
            ("time", *dims),
            zlib=True,
            complevel=_SEASON_COMPLEVEL,
            chunksizes=(1, sizes[0], *(min(n, _SEASON_TILE) for n in sizes[1:])),
            fill_value=np.nan,
        )
        tp.attrs.update(first_slice.attrs)

        def write(i: int, sliced) -> None:
            tp[i] = sliced.transpose(*dims).values

        yield write


def generate_season_forecast_netcdf(
    plan: SeasonPlan,
    member: str,
    scratch_root: Path,
    out_path: Path,
    store: Path | str,
) -> Path:
    """In-process season pipeline (local runner): sweep the store, roll out only
    the member's missing issue dates, then assemble its season NetCDF. Modal runs
    the same three steps across CPU and GPU containers (modal/forecasts_app.py)."""
    run = plan.run(member)
    key = plan.key(run)
    missing = unstored_issue_dates(store, key, list(run.issue_dates))
    stored_count = len(run.issue_dates) - len(missing)
    print(f"==> {stored_count}/{len(run.issue_dates)} issue date(s) stored")
    roll_out_issue_dates(run, key, missing, scratch_root / "rollouts", store)
    return assemble_season_netcdf(store, key, run, scratch_root, out_path)


def bundle_files(files: list[Path]) -> bytes:
    """Tar.gz a set of files, matching modal/blending_app.py's forecast_bundles
    convention (one bundle per model, containing its `{year}.nc` files)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in files:
            tar.add(path, arcname=path.name)
    return buffer.getvalue()


def season_output_name(model_id: str) -> str:
    """Filename a forecast job publishes one model's raw season rollout under."""
    return f"{model_id}_season_forecast.nc"


def scores_against_blend(config: dict) -> bool:
    """Whether a forecast job scores its seasons against a trained blend. A raw
    forecast (no blend) only rolls out and publishes each model's season."""
    return bool(config.get("blend_config_snapshot"))


def publish_season_files(members: list[str], staging_dir: Path, output_dir: Path) -> None:
    """Copy each member's staged `<member>.nc` season to the job's outputs under
    its published name."""
    import shutil

    output_dir.mkdir(parents=True, exist_ok=True)
    for member in members:
        shutil.copy(staging_dir / f"{member}.nc", output_dir / season_output_name(member))


# ---------------------------------------------------------------------------
# Variable selection in earth2studio output
# ---------------------------------------------------------------------------


def variable_candidates(variable: str) -> tuple[str, ...]:
    known = {
        "t2m": ("t2m", "2t", "t2m_0m", "temperature_2m"),
        "u10": ("u10", "10u", "u10m", "u-component_of_wind_10m"),
        "v10": ("v10", "10v", "v10m", "v-component_of_wind_10m"),
        "tcwv": ("tcwv", "pwat"),
        "msl": ("msl", "prmsl"),
        "u850": ("u850",),
        "v850": ("v850",),
        "q850": ("q850",),
        "z500": ("z500",),
        # AIFS/FuXi/GraphCastSmall name their precip output "tp06" (6h
        # accumulation). The 12h-step WeatherNext models (GenCastMini,
        # GraphCastOperational) use earth2studio's temporal-statistic label
        # "tp:sum:12h" since 1.0, "tp12" before it.
        "tp": ("tp06", "tp12", "tp:sum:6h", "tp:sum:12h", "tp"),
    }
    return known.get(variable, (variable,))


def array_with_variable_coord(dataset):
    for name in ("fields", "output", "forecast"):
        if name in dataset and "variable" in dataset[name].coords:
            return dataset[name]
    for data_array in dataset.data_vars.values():
        if "variable" in data_array.coords:
            return data_array
    return None


def select_variable(dataset, variable: str):
    candidates = variable_candidates(variable)
    data_array = array_with_variable_coord(dataset)
    if data_array is not None:
        available = [str(v) for v in data_array.coords["variable"].values]
        for candidate in candidates:
            if candidate in available:
                return data_array.sel(variable=candidate)
        raise KeyError(f"None of {candidates} found in variables {available[:12]}")

    for candidate in candidates:
        if candidate in dataset.data_vars:
            return dataset[candidate]
    available = list(dataset.data_vars)
    raise KeyError(f"None of {candidates} found in forecast arrays {available[:12]}")
