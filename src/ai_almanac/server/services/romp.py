"""ROMP integration: the value types ROMP accepts and the config file it reads.

ROMP reads its config by exec()ing Python source, and the Modal runner hands
these values to ROMP through environment variables. Every value that reaches
ROMP is therefore parsed into one of the types below first, and serialized
back in one canonical form, so no free-form text can reach that source.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    PlainSerializer,
    StringConstraints,
    TypeAdapter,
    WithJsonSchema,
)

_NAME_CHARS = r"A-Za-z0-9_.\-"
_MODEL_NAME_PART = re.compile(f"[{_NAME_CHARS}]+")


def romp_safe_model_name(name: str) -> str:
    """ROMP model names allow only name characters; collapse anything else to underscores."""
    return "_".join(_MODEL_NAME_PART.findall(str(name))) or "model"


def _comma_separated(value: object) -> object:
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    if isinstance(value, int) and not isinstance(value, bool):
        return (value,)
    return value


def _joined(values: tuple[int, ...]) -> str:
    return ",".join(str(value) for value in values)


def _all_members_or_indices(value: object) -> object:
    if value is None:
        return "All"
    if isinstance(value, bool):
        raise ValueError("members must be 'All', an integer >= 2, or member indices")
    if isinstance(value, int):
        if value < 2:
            raise ValueError("Fair Brier Score and RPS require at least 2 ensemble members")
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() == "all":
            return "All"
        if "," not in stripped:
            try:
                count = int(stripped)
            except ValueError as exc:
                raise ValueError(
                    "members must be 'All', an integer >= 2, or comma-separated member indices"
                ) from exc
            if count < 2:
                raise ValueError("Fair Brier Score and RPS require at least 2 ensemble members")
            return count
        parts = tuple(part.strip() for part in stripped.split(",") if part.strip())
        if len(parts) < 2:
            raise ValueError("Fair Brier Score and RPS require at least 2 ensemble members")
        try:
            indices = tuple(int(part) for part in parts)
        except ValueError as exc:
            raise ValueError(
                "members must be 'All', an integer >= 2, or comma-separated member indices"
            ) from exc
        if len(set(indices)) != len(indices):
            raise ValueError("member indices must not contain duplicates")
        return indices
    if isinstance(value, list | tuple):
        if any(isinstance(item, bool | float) for item in value):
            raise ValueError("member indices must be integers")
        if len(value) < 2:
            raise ValueError("Fair Brier Score and RPS require at least 2 ensemble members")
        try:
            indices = tuple(int(item) for item in value)
        except (TypeError, ValueError) as exc:
            raise ValueError("member indices must be integers") from exc
        if len(set(indices)) != len(indices):
            raise ValueError("member indices must not contain duplicates")
        return indices
    return value


def _members_text(value: str | int | tuple[int, ...]) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    return _joined(value)


def _without_parent_segments(value: str) -> str:
    if ".." in value.split("/"):
        raise ValueError("must not contain '..' path segments")
    return value


Weekday = Annotated[int, Field(ge=0, le=6)]
EnsembleMember = Annotated[int, Field(ge=0, le=9999)]
MemberCount = Annotated[int, Field(ge=2, le=9999)]
Year = Annotated[int, Field(ge=1800, le=2300)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=360)]

InitDays = Annotated[
    tuple[Weekday, ...],
    BeforeValidator(_comma_separated),
    Field(min_length=1, max_length=7),
    PlainSerializer(_joined),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": r"^\s*[0-6](\s*,\s*[0-6])*\s*$",
            "description": "Comma-separated weekday numbers, Monday = 0 (e.g. '0,3').",
        }
    ),
]
"""Forecast initialization weekdays; accepts '0,3' or [0, 3], serializes as '0,3'."""

Members = Annotated[
    Literal["All"] | MemberCount | Annotated[tuple[EnsembleMember, ...], Field(min_length=2)],
    BeforeValidator(_all_members_or_indices),
    PlainSerializer(_members_text),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": r"^\s*(All|all|\d{1,4}(\s*,\s*\d{1,4})*)\s*$",
            "description": (
                "'All', an ensemble member count >= 2 (e.g. '11'), or "
                "comma-separated ensemble member indices (e.g. '0,1,2')."
            ),
        }
    ),
]
"""Ensemble members to score; accepts 'All', count >= 2 (e.g. 11 / '11'), or indices '0,1' / [0, 1]."""

RompName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, pattern=f"^[A-Za-z0-9_][{_NAME_CHARS}]*$", max_length=128
    ),
]
"""Variable, dataset, model, region, or event names: letters, digits, '_', '.', '-'."""

FilePattern = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, pattern=r"^[A-Za-z0-9_.\-{}*?]+(/[A-Za-z0-9_.\-{}*?]+)*$"
    ),
    Field(max_length=256),
    AfterValidator(_without_parent_segments),
]
"""Relative file-name pattern where '{}' stands for the year, e.g. 'chirps_{}.nc'."""

DataPath = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^(gs://)?[A-Za-z0-9_.\-/ ]+$"),
    Field(max_length=1024),
    AfterValidator(_without_parent_segments),
]
"""A gs:// URI or filesystem path to a NetCDF file or directory."""

ModelDims = dict[Literal["init_time", "step", "member", "lat", "lon"], RompName]
"""ROMP's forecast dim names mapped to the names used in the model files."""

# render_romp_config's verification windows end on day 30, so a benchmark scores at least that many.
DEFAULT_MAX_FORECAST_DAY = 30

_INIT_DAYS = TypeAdapter(InitDays)
_MEMBERS = TypeAdapter(Members)
_MODEL_DIMS = TypeAdapter(ModelDims | None)
_DATE = TypeAdapter(date)


def _date_tuple(value: object) -> tuple[int, int, int]:
    parsed = _DATE.validate_python(value)
    return parsed.year, parsed.month, parsed.day


def _members(value: object) -> str | int | tuple[int, ...]:
    return _MEMBERS.validate_python(value)


def default_lead_schedule(
    max_forecast_day: int,
) -> tuple[tuple[tuple[int, int], ...], tuple[int, ...], tuple[tuple[int, int], ...]]:
    """Default verification windows, tolerances, and 5-day bins covering 1..max_forecast_day."""
    if max_forecast_day < 15:
        raise ValueError(f"max_forecast_day must be at least 15, got {max_forecast_day}")

    windows: list[tuple[int, int]] = []
    start = 1
    while start <= max_forecast_day:
        end = min(start + 14, max_forecast_day)
        if start == end and windows:
            prev_start, _ = windows[-1]
            windows[-1] = (prev_start, end)
        else:
            windows.append((start, end))
        start += 15

    tolerances = tuple(3 if index == 0 else 5 for index in range(len(windows)))

    bins: list[tuple[int, int]] = []
    bin_start = 1
    while bin_start <= max_forecast_day:
        bin_end = min(bin_start + 4, max_forecast_day)
        if bin_start == bin_end and bins:
            prev_start, _ = bins[-1]
            bins[-1] = (prev_start, bin_end)
        else:
            bins.append((bin_start, bin_end))
        bin_start += 5

    return tuple(windows), tolerances, tuple(bins)


def _month_day_tuple(value: object) -> tuple[int, int] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not re.fullmatch(r"\d{2}-\d{2}", stripped):
            raise ValueError(f"Expected MM-DD calendar date, got {value!r}")
        parsed = datetime.strptime(f"2001-{stripped}", "%Y-%m-%d")
        return parsed.month, parsed.day
    if isinstance(value, list | tuple) and len(value) == 2:
        month, day = int(value[0]), int(value[1])
        parsed = datetime.strptime(f"2001-{month:02d}-{day:02d}", "%Y-%m-%d")
        return parsed.month, parsed.day
    raise ValueError(f"Expected MM-DD calendar date or (month, day), got {value!r}")


def _int_pairs(value: object) -> tuple[tuple[int, int], ...]:
    return tuple((int(start), int(end)) for start, end in value)  # type: ignore[union-attr]


def parse_model_dims(value: object) -> dict[str, str] | None:
    """Parse a forecast dims mapping; raises pydantic.ValidationError for unsafe names."""
    return _MODEL_DIMS.validate_python(value or None)


def _init_days(value: object) -> tuple[int, ...]:
    return _INIT_DAYS.validate_python(value or "0,3")


def _year_list(value: object) -> tuple[int, ...] | None:
    """Explicit years for ROMP to evaluate; None makes it use the full date range."""
    if not isinstance(value, list | tuple) or not value:
        return None
    return tuple(int(year) for year in value)


def obs_file_pattern(config: dict) -> str:
    """The pattern the scoring engine opens observation files by."""
    params = config.get("romp_params") or {}
    dataset = config.get("dataset_config") or {}
    return str(params.get("obs_file_pattern") or dataset.get("obs_file_pattern") or "{}.nc")


def model_file_pattern(config: dict) -> str:
    """The pattern the scoring engine opens model files by, one file per year."""
    params = config.get("romp_params") or {}
    model = config.get("model_config") or {}
    return str(params.get("file_pattern") or model.get("file_pattern") or "{}.nc")


def year_file_name(pattern: str, year: int) -> str:
    """The file a one-file-per-year pattern such as 'chirps_{}.nc' names for `year`."""
    return pattern.replace("{}", str(year))


def _scored_dates(config: dict) -> tuple[object, object]:
    params = config.get("romp_params") or {}
    model = config.get("model_config") or {}
    return (
        params.get("start_date") or model.get("start_date"),
        params.get("end_date") or model.get("end_date"),
    )


def model_file_names(config: dict) -> frozenset[str] | None:
    """The model files a run scores, one per year of its dates; None when it has no dates."""
    start, end = _scored_dates(config)
    if not (start and end):
        return None
    pattern = model_file_pattern(config)
    years = range(_date_tuple(start)[0], _date_tuple(end)[0] + 1)
    return frozenset(year_file_name(pattern, year) for year in years)


def render_romp_config(config: dict, output_dir: Path, figure_dir: Path) -> str:
    params = config.get("romp_params") or {}
    model = config.get("model_config") or {}
    dataset = config.get("dataset_config") or {}
    ref_model_config = config.get("ref_model_config") or {}

    obs_dir = str(config["obs_dir"])
    model_dir = str(config["model_dir"])
    model_name = str(config["model_name"])
    obs_pattern = obs_file_pattern(config)
    obs_var = str(params.get("obs_var") or dataset.get("obs_var") or "RAINFALL")
    model_pattern = model_file_pattern(config)
    model_var = str(params.get("model_var") or model.get("model_var") or "tp")
    start_date, end_date = map(_date_tuple, _scored_dates(config))
    ref_model = str(params.get("ref_model") or config.get("ref_model") or "climatology")
    ref_model_dir = str(params.get("ref_model_dir") or config.get("ref_model_dir") or obs_dir)
    if ref_model_config:
        ref_model_pattern = str(ref_model_config.get("file_pattern") or obs_pattern)
        ref_model_var = str(ref_model_config.get("model_var") or obs_var)
        ref_model_unit_cvt = ref_model_config.get("unit_cvt")
        ref_model_dims = parse_model_dims(ref_model_config.get("forecast_dims"))
    else:
        ref_model_pattern = obs_pattern
        ref_model_var = obs_var
        ref_model_unit_cvt = dataset.get("unit_cvt")
        ref_model_dims = None

    max_forecast_day = int(params.get("max_forecast_day") or DEFAULT_MAX_FORECAST_DAY)
    needs_default_schedule = (
        params.get("verification_window_list") is None or params.get("day_bins") is None
    )
    if needs_default_schedule:
        schedule_day = max_forecast_day if max_forecast_day >= 15 else DEFAULT_MAX_FORECAST_DAY
        default_windows, default_tolerances, default_bins = default_lead_schedule(schedule_day)
    else:
        default_windows, default_tolerances, default_bins = (), (), ()
    if params.get("verification_window_list") is not None:
        verification_window_list = _int_pairs(params["verification_window_list"])
    else:
        verification_window_list = default_windows
    if params.get("tolerance_days_list") is not None:
        tolerance_days_list = tuple(int(t) for t in params["tolerance_days_list"])
    elif params.get("verification_window_list") is not None:
        tolerance_days_list = tuple(
            3 if index == 0 else 5 for index in range(len(verification_window_list))
        )
    else:
        tolerance_days_list = default_tolerances
    day_bins = (
        _int_pairs(params["day_bins"]) if params.get("day_bins") is not None else default_bins
    )
    onset_pct = (
        float(params["onset_percentage_threshold"])
        if params.get("onset_percentage_threshold") is not None
        else 0.5
    )

    values = {
        "project_name": f"AI Almanac job {config.get('job_id', '')}".strip(),
        "work_dir": str(output_dir),
        "pkg_dir": str(output_dir),
        "layout": ("model", "verification_window"),
        "model_list": (model_name,),
        "obs": str(params.get("obs") or dataset.get("source_name") or "observations"),
        "obs_dir": obs_dir,
        "obs_file_pattern": (obs_pattern,),
        "obs_var": obs_var,
        "obs_unit_cvt": dataset.get("unit_cvt"),
        "ref_model": ref_model,
        "ref_model_dir": ref_model_dir,
        "ref_model_file_pattern": ref_model_pattern,
        "ref_model_var": ref_model_var,
        "ref_model_unit_cvt": ref_model_unit_cvt,
        "ref_model_dims": ref_model_dims,
        "model_dir_list": (model_dir,),
        "model_var_list": (model_var,),
        "unit_cvt_list": (model.get("unit_cvt"),),
        "file_pattern_list": (model_pattern,),
        "model_dims_list": (parse_model_dims(model.get("forecast_dims")),),
        "region": str(params.get("region") or config.get("romp_region") or "Ethiopia"),
        "lat_min": params.get("lat_min"),
        "lat_max": params.get("lat_max"),
        "lon_min": params.get("lon_min"),
        "lon_max": params.get("lon_max"),
        "nc_mask": params.get("nc_mask"),
        "land_only": bool(params.get("land_only", True)),
        "shp_only": bool(params.get("shp_only", True)),
        "shpfile_dir": None,
        "polygon": False,
        "wet_init": params.get("wet_init", 1),
        "wet_threshold": params.get("wet_threshold", 20),
        "wet_spell": params.get("wet_spell", 3),
        "dry_threshold": 1,
        "dry_spell": params.get("dry_spell", 7),
        "dry_extent": params.get("dry_extent", 0),
        "thresh_file": params.get("thresh_file"),
        "onset_rule": params.get("onset_rule") or "legacy",
        "onset_rule_params": params.get("onset_rule_params"),
        "thresh_var": params.get("thresh_var") or None,
        "onset_percentage_threshold": onset_pct,
        "mok": _month_day_tuple(params.get("mok")),
        "fallback_date": _month_day_tuple(params.get("fallback_date")),
        "start_date": start_date,
        "end_date": end_date,
        "start_year_clim": int(params.get("start_year_clim") or start_date[0]),
        "end_year_clim": int(params.get("end_year_clim") or end_date[0]),
        "init_days": _init_days(params.get("init_days")),
        "years": _year_list(params.get("years")),
        "years_clim": _year_list(params.get("years_clim")),
        "date_filter_year": int(params.get("date_filter_year") or start_date[0]),
        "verification_window_list": verification_window_list,
        "tolerance_days_list": tolerance_days_list,
        "max_forecast_day": max_forecast_day,
        "day_bins": day_bins,
        "FAR": True,
        "MAE": True,
        "MR": True,
        "probabilistic": bool(params.get("probabilistic", False)),
        "members": _members(params.get("members")),
        "BS": True,
        "RPS": True,
        "AUC": True,
        "Reliability": True,
        "skill_score": True,
        "dir_out": str(output_dir),
        "dir_fig": str(figure_dir),
        "save_fig": False,
        "save_nc_spatial_far_mr_mae": True,
        "save_csv_score": True,
        "save_nc_climatology": True,
        "plot_spatial_far_mr_mae": False,
        "plot_heatmap_bss_auc": False,
        "plot_reliability": False,
        "plot_portrait": False,
        "plot_climatology_onset": False,
        "plot_panel_heatmap_error": False,
        "plot_panel_heatmap_skill": False,
        "plot_bar_bss_rpss_auc": False,
        "show_plot": False,
        "show_panel": False,
        "parallel": bool(params.get("parallel", not params.get("probabilistic", False))),
        "debug": False,
    }
    return "\n".join(f"{key} = {value!r}" for key, value in values.items()) + "\n"


def write_romp_config(job_id: str, config: dict, output_dir: Path, figure_dir: Path) -> Path:
    job_config = {**config, "job_id": job_id}
    path = output_dir.parent / "romp-config.in"
    path.write_text(render_romp_config(job_config, output_dir, figure_dir))
    return path
