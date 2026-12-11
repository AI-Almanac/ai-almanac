"""
Modal app for AI Almanac.

Defines the ROMP job runner as a Modal function. Deploy with:
    modal deploy modal/app.py

The backend calls this via modal.Function.from_name() — no direct import needed.

Production GCS secrets (create once via CLI):
    modal secret create gcp-service-account SERVICE_ACCOUNT_JSON="$(cat key.json)"
    modal secret create gcr-credentials REGISTRY_USERNAME="_json_key" REGISTRY_PASSWORD="$(cat key.json)"

For GCS-free dev deployment, set:
    ALMANAC_MODAL_ENABLE_GCS=0
    ALMANAC_MODAL_ROMP_IMAGE_URI=<image Modal can pull>
    ALMANAC_MODAL_GCR_SECRET_NAME=   # empty when the image does not need auth
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import modal

app = modal.App("almanac-romp")

ENABLE_GCS_FUNCTIONS = os.environ.get("ALMANAC_MODAL_ENABLE_GCS", "1").lower() not in {
    "0",
    "false",
    "no",
}
# Pinned by digest: Modal caches from_registry builds by the image string, so a
# mutable tag like :latest keeps serving whatever it resolved to first. Bump this
# when ROMP changes, together with the momp rev in src/ai_almanac/envs/benchmark.pixi.toml
# and analysis.pixi.toml.
# This digest is romp:sha-08ab75b, AI-Almanac/ROMP main at 08ab75b.
ROMP_IMAGE_URI = os.environ.get(
    "ALMANAC_MODAL_ROMP_IMAGE_URI",
    "us-central1-docker.pkg.dev/ai-almanac/almanac/romp@sha256:4161e42722fc299d01a933663d8ec9abd8a35c1418adf3ed53865ae9e0ff34b6",
)
GCR_SECRET_NAME = os.environ.get("ALMANAC_MODAL_GCR_SECRET_NAME", "gcr-credentials")
GCP_SECRET_NAME = os.environ.get("ALMANAC_MODAL_GCP_SECRET_NAME", "gcp-service-account")

# ROMP scores ensembles and the climatology reference single-threaded, which at
# 0.25° over India runs past 2h. Billed on actual runtime, not the ceiling.
BENCHMARK_TIMEOUT_S = 6 * 3600


def _media_type_for_filename(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".webp"):
        return "image/webp"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return "image/jpeg"
    if lower.endswith(".gif"):
        return "image/gif"
    return "application/octet-stream"


def _build_runner_script(code: str, compute_call: str) -> str:
    return f"""\
import json
import os
import traceback
from pathlib import Path

ARTIFACT_DIR = Path(os.environ["ARTIFACT_DIR"])
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

def media_type_for_filename(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".webp"):
        return "image/webp"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return "image/jpeg"
    if lower.endswith(".gif"):
        return "image/gif"
    return "application/octet-stream"

def save_figure(fig, filename="figure.webp", format=None, label=None, **savefig_kwargs):
    if format is None:
        suffix = Path(filename).suffix.lower()
        format = suffix.lstrip(".") if suffix else "webp"
    path = ARTIFACT_DIR / filename
    defaults = {{"dpi": 150, "bbox_inches": "tight"}}
    defaults.update(savefig_kwargs)
    fig.savefig(path, format=format, **defaults)
    return {{
        "kind": "figure",
        "filename": filename,
        "label": label,
        "media_type": media_type_for_filename(filename),
    }}

{code}

try:
    result = {compute_call}
    if not isinstance(result, dict):
        result = {{"value": result}}
    artifacts = []
    if isinstance(result.get("artifacts"), list):
        artifacts.extend(result.pop("artifacts"))
    forbidden_keys = {{"image", "image_data", "figure", "figure_data"}}
    bad_keys = sorted(key for key in result.keys() if key in forbidden_keys)
    if bad_keys:
        raise ValueError(
            "Do not return base64 or inline image data. "
            "Use save_figure(...) and return the artifact under 'artifacts'. "
            f"Forbidden keys: {{', '.join(bad_keys)}}"
        )
    print(json.dumps({{"ok": True, "result": result, "artifacts": artifacts}}))
except Exception as exc:
    print(json.dumps({{"ok": False, "error": str(exc), "traceback": traceback.format_exc()}}))
"""


def _run_generated_code(
    code: str, compute_call: str, extra_env: dict[str, str] | None = None, timeout: int = 90
) -> dict:
    import json as _json

    artifact_dir = Path(tempfile.mkdtemp(prefix="chat-artifacts-"))
    runner_script = _build_runner_script(code, compute_call)
    env = dict(os.environ)
    env["ARTIFACT_DIR"] = str(artifact_dir)
    if extra_env:
        env.update(extra_env)

    proc = subprocess.run(
        ["python", "-c", runner_script],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    if not stdout.strip():
        return {"ok": False, "error": stderr or "Generated code produced no output"}

    try:
        payload = _json.loads(stdout.strip())
    except _json.JSONDecodeError:
        return {"ok": False, "error": f"Non-JSON output: {stdout[:500]}", "stderr": stderr[:500]}

    if not isinstance(payload, dict):
        return {"ok": False, "error": "Generated code returned an invalid payload"}
    if not payload.get("ok"):
        return payload

    enriched_artifacts = []
    for artifact in payload.get("artifacts", []):
        filename = artifact.get("filename")
        if not filename:
            continue
        path = artifact_dir / filename
        if not path.exists():
            return {"ok": False, "error": f"Artifact file not found: {filename}"}
        enriched_artifacts.append(
            {
                **artifact,
                "data": path.read_bytes(),
                "media_type": artifact.get("media_type") or _media_type_for_filename(filename),
            }
        )
    payload["artifacts"] = enriched_artifacts
    return payload


@app.local_entrypoint()
def test(job_id: str, config_json: str, outputs_bucket: str):
    """CLI smoke-test entry: modal run modal/app.py --job-id=x --config-json='{...}' --outputs-bucket=y"""
    import json

    run_benchmark.remote(job_id, json.loads(config_json), outputs_bucket)


# Use the base ROMP image — the wrapper image's entrypoint would run at container
# start before Modal's runner, causing failures. The Modal function handles all
# staging itself so the wrapper is not needed.
romp_image = modal.Image.from_registry(
    ROMP_IMAGE_URI,
    secret=modal.Secret.from_name(GCR_SECRET_NAME) if GCR_SECRET_NAME else None,
).dockerfile_commands(
    [
        # Clear the relative-path entrypoint so Modal can layer on top without
        # it trying to exec scripts/entrypoint.sh from the wrong working directory.
        "ENTRYPOINT []",
        "CMD []",
        "RUN pip install --no-cache-dir google-cloud-storage",
    ]
)

gcp_secret = modal.Secret.from_name(GCP_SECRET_NAME) if ENABLE_GCS_FUNCTIONS else None

_SERVICES_DIR = Path(__file__).resolve().parents[1] / "src/ai_almanac/server/services"
EXTENDED_METRICS_RUNNER = _SERVICES_DIR / "extended_metrics.py"
FOCUS_AREA_MODULE = _SERVICES_DIR / "focus_area.py"
ROMP_SETTINGS_MODULE = _SERVICES_DIR / "romp.py"

# Extends the ROMP image with the ERA5 ARCO reader's stack, dask for the
# rainfall metrics' open_mfdataset, and the bundled scripts.
benchmark_image = (
    romp_image.pip_install("dask", "gcsfs", "s3fs", "zarr", "pydantic")
    .add_local_file(EXTENDED_METRICS_RUNNER, "/almanac/extended_metrics.py")
    .add_local_file(FOCUS_AREA_MODULE, "/almanac/focus_area.py")
    .add_local_file(ROMP_SETTINGS_MODULE, "/almanac/almanac_romp.py")
    .add_local_python_source("ai_almanac_tools")
)


# ---------------------------------------------------------------------------
# Shared staging helpers
# ---------------------------------------------------------------------------


def _split_gcs_uri(uri: str, label: str) -> tuple[str, str]:
    if not uri.startswith("gs://"):
        raise ValueError(
            f"{label} must be a GCS URI for Modal production runs; got {uri!r}. "
            "Use JOB_RUNNER=modal-local for local filesystem inputs."
        )
    bucket_name, _, prefix = uri.removeprefix("gs://").partition("/")
    if not bucket_name:
        raise ValueError(f"{label} has no bucket name: {uri!r}")
    return bucket_name, prefix


# The GCS client's default retry gives up 120 s after a download starts, counting
# time spent streaming, so a multi-GB model year sharing bandwidth with seven
# others fails on one dropped connection near the end. Retries resume mid-file.
STAGING_RETRY_TIMEOUT_S = 30 * 60


def _failed_downloads(names: list[str], results: list) -> dict[str, Exception]:
    return {
        name: result
        for name, result in zip(names, results, strict=True)
        if isinstance(result, Exception)
    }


def _staging_failure_message(label: str, failures: dict[str, Exception]) -> str:
    details = "; ".join(f"{name}: {error}" for name, error in failures.items())
    return f"Could not download {len(failures)} {label} file(s): {details}"


def _download_blobs(bucket, prefix: str, names: list[str], local_dir: Path, label: str) -> None:
    """Download every named blob into local_dir, raising if any is missing or incomplete."""
    from google.cloud.storage import transfer_manager
    from google.cloud.storage.retry import DEFAULT_RETRY

    results = transfer_manager.download_many_to_path(
        bucket,
        names,
        str(local_dir),
        blob_name_prefix=prefix,
        download_kwargs={"retry": DEFAULT_RETRY.with_timeout(STAGING_RETRY_TIMEOUT_S)},
        worker_type="thread",
    )
    failures = _failed_downloads(names, results)
    if failures:
        raise RuntimeError(_staging_failure_message(label, failures))


def _keep_all(_name: str) -> bool:
    return True


def _stage_gcs_prefix(client, uri: str, local_dir: Path, label: str, keep=_keep_all) -> int:
    """Download the direct children of a GCS prefix that `keep` accepts into local_dir.

    Only names the prefix actually lists are fetched, so a file pattern never reaches
    outside the source's own folder.
    """
    bucket_name, prefix = _split_gcs_uri(uri, f"{label}_dir")
    prefix = prefix.rstrip("/") + "/"
    names = [
        blob.name[len(prefix) :]
        for blob in client.list_blobs(bucket_name, prefix=prefix, delimiter="/")
        if blob.name[len(prefix) :] and not blob.name[len(prefix) :].endswith("/")
    ]
    names = [name for name in names if keep(name)]
    if names:
        _download_blobs(client.bucket(bucket_name), prefix, names, local_dir, label)
    return len(names)


def _s3_filesystem():
    import s3fs

    # Modal holds no AWS credentials, so only public buckets are readable.
    return s3fs.S3FileSystem(anon=True)


def _download_or_error(fs, remote: str, local: Path) -> Exception | None:
    try:
        fs.get_file(remote, str(local))
    except Exception as exc:
        return exc
    return None


def _stage_s3_prefix(fs, uri: str, local_dir: Path, label: str, keep=_keep_all) -> int:
    """Download the direct children of an s3:// prefix that `keep` accepts into local_dir."""
    from concurrent.futures import ThreadPoolExecutor

    prefix = uri.removeprefix("s3://").rstrip("/")
    names = [key[len(prefix) + 1 :] for key in fs.find(prefix, maxdepth=1)]
    names = [name for name in names if name and keep(name)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda name: _download_or_error(fs, f"{prefix}/{name}", local_dir / name), names
            )
        )
    failures = _failed_downloads(names, results)
    if failures:
        raise RuntimeError(_staging_failure_message(label, failures))
    return len(names)


def _stage_prefix(client, uri: str, local_dir: Path, label: str, keep=_keep_all) -> int:
    if uri.startswith("s3://"):
        return _stage_s3_prefix(_s3_filesystem(), uri, local_dir, label, keep)
    return _stage_gcs_prefix(client, uri, local_dir, label, keep)


def _extract_local_bundle(bundle: bytes, stage_root: Path) -> tuple[Path, Path]:
    """Extract a backend-created obs/model tarball for GCS-free dev runs."""
    bundle_path = stage_root / "inputs.tar.gz"
    bundle_path.write_bytes(bundle)
    with tarfile.open(bundle_path, mode="r:gz") as tar:
        for member in tar.getmembers():
            target = (stage_root / member.name).resolve()
            if not str(target).startswith(str(stage_root.resolve())):
                raise ValueError(f"Unsafe path in input bundle: {member.name}")
        tar.extractall(stage_root)
    return stage_root / "obs", stage_root / "model"


def _log(message: str) -> None:
    print(message, flush=True)


class _LogTee:
    def __init__(self, *streams):
        self._streams = streams

    def write(self, data: str) -> int:
        for stream in self._streams:
            stream.write(data)
            stream.flush()
        return len(data)

    def flush(self) -> None:
        for stream in self._streams:
            stream.flush()


def _size_summary(obj) -> str:
    sizes = getattr(obj, "sizes", {})
    if not sizes:
        return "size=unknown"
    return ", ".join(f"{name}={value}" for name, value in sizes.items())


def _required_obs_date_ranges(
    romp_params: dict,
    dataset_config: dict,
) -> list[tuple[datetime, datetime]]:
    start = datetime.strptime(romp_params.get("start_date", "2019-05-01"), "%Y-%m-%d")
    end = datetime.strptime(romp_params.get("end_date", "2024-07-31"), "%Y-%m-%d")
    start_year = int(romp_params.get("start_year_clim", start.year))
    end_year = int(romp_params.get("end_year_clim", end.year))
    end_buffer_days = int(dataset_config.get("obs_end_buffer_days", 47))

    fallback_date = romp_params.get("fallback_date")
    if isinstance(fallback_date, str):
        fallback_month_day = datetime.strptime(fallback_date, "%m-%d")
        start_month, start_day = min(
            (start.month, start.day),
            (fallback_month_day.month, fallback_month_day.day),
        )
    else:
        start_month, start_day = start.month, start.day

    years = range(min(start.year, start_year), max(end.year, end_year) + 1)
    return [
        (
            datetime(year, start_month, start_day),
            datetime(year, end.month, end.day) + timedelta(days=end_buffer_days),
        )
        for year in years
    ]


def _remote_obs_provider(config: dict) -> str:
    return str(config.get("provider", "local")).lower()


def _uses_remote_obs(config: dict) -> bool:
    return _remote_obs_provider(config) == "era5_arco"


def _fetch_remote_obs(dataset_config: dict, romp_params: dict, local_obs: Path) -> None:
    provider = _remote_obs_provider(dataset_config)
    _log(f"==> Preparing remote obs provider={provider}")
    if provider == "era5_arco":
        _fetch_era5_daily_precip_from_arco(dataset_config, romp_params, local_obs)
        return
    raise ValueError(f"Unsupported remote obs provider: {provider!r}")


def _write_romp_daily_obs_files(by_year: dict[int, list], obs_var: str, local_obs: Path) -> None:
    import numpy as np
    import pandas as pd
    import xarray as xr

    for year, parts in sorted(by_year.items()):
        _log(f"  writing obs file for {year}: {len(parts)} daily chunks")
        da = xr.concat(parts, dim="time").sortby("time")
        _, unique_indexes = np.unique(pd.to_datetime(da.time.values), return_index=True)
        da = da.isel(time=sorted(unique_indexes))
        da = da.rename({"time": "TIME", "lat": "LATITUDE", "lon": "LONGITUDE"})
        da = da.transpose("TIME", "LATITUDE", "LONGITUDE")
        da.name = obs_var
        out_ds = da.to_dataset()
        out_ds[obs_var].attrs.update({"units": "mm/day", "time_step": "day"})
        out_path = local_obs / f"{year}.nc"
        _log(f"  saving {out_path.name}: {_size_summary(out_ds)}")
        out_ds.to_netcdf(out_path)
        _log(f"  wrote: {out_path.name} ({out_ds.sizes.get('TIME', 0)} days)")


@contextmanager
def _tool_logs_to_stdout():
    """Send ai_almanac_tools progress logs to stdout, which the run log tees."""
    tools_logger = logging.getLogger("ai_almanac_tools")
    handler = logging.StreamHandler(sys.stdout)
    previous_level = tools_logger.level
    tools_logger.addHandler(handler)
    tools_logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        tools_logger.removeHandler(handler)
        tools_logger.setLevel(previous_level)


def _fetch_era5_daily_precip_from_arco(
    dataset_config: dict,
    romp_params: dict,
    local_obs: Path,
) -> None:
    import gc

    import xarray as xr
    from ai_almanac_tools.bbox import BBox
    from ai_almanac_tools.sources import era5_arco

    source_url = dataset_config.get("arco_url", era5_arco.URL)
    precip_var = dataset_config.get("precip_var", era5_arco.PRECIP_VARIABLE)
    obs_var = romp_params.get("obs_var", "RAINFALL")
    unit_cvt = float(dataset_config.get("unit_cvt", era5_arco.METRES_TO_MM))
    bbox = BBox.parse(dataset_config.get("lat_bounds"), dataset_config.get("lon_bounds"))
    ranges = _required_obs_date_ranges(romp_params, dataset_config)

    first_start = min(start for start, _ in ranges)
    last_end = max(end for _, end in ranges)
    requested_days = sum((end - start).days + 1 for start, end in ranges)
    _log(
        "==> Fetching ERA5 daily total precipitation from ARCO ERA5 "
        f"({first_start.date()} to {last_end.date()}, "
        f"windows={len(ranges)}, days={requested_days})"
    )

    # Checked up front so a recent season past the store fails before hours of earlier fetches.
    era5_arco.require_coverage(
        era5_arco.open_hourly(source_url, precip_var), first_start.date(), last_end.date()
    )

    for index, (start, end) in enumerate(ranges, start=1):
        _log(f"  ARCO window {index}/{len(ranges)}: processing {start.date()} to {end.date()}")

        # Open a fresh store for each window so the Zarr chunk cache is bounded to
        # one season's worth of reads and is released before the next window.
        _log(f"  opening ARCO Zarr store: {source_url}")
        hourly = era5_arco.open_hourly(source_url, precip_var)
        _log(f"  prepared ARCO source variable: {_size_summary(hourly)}")
        with _tool_logs_to_stdout():
            month_paths = era5_arco.write_daily_months(
                hourly,
                start.date(),
                end.date(),
                local_obs,
                bbox=bbox,
                scale=unit_cvt,
                name=obs_var,
            )
        del hourly
        gc.collect()

        for year, paths in sorted(month_paths.items()):
            datasets = [xr.open_dataset(path) for path in paths]
            try:
                parts = [
                    _canonicalize_data_array(ds_part[obs_var].astype(float), obs_var).load()
                    for ds_part in datasets
                ]
            finally:
                for ds_part in datasets:
                    ds_part.close()
            _write_romp_daily_obs_files({year: parts}, obs_var, local_obs)
            for path in paths:
                path.unlink(missing_ok=True)
            del datasets, parts
            gc.collect()


def _canonical_dim_name(name: str) -> str:
    lower = name.lower()
    if lower in {"time", "valid_time"}:
        return "time"
    if lower in {"lat", "latitude"}:
        return "lat"
    if lower in {"lon", "longitude"}:
        return "lon"
    return name


def _canonicalize_data_array(da, variable_name: str):
    rename = {
        name: canonical
        for name in set(da.dims).union(da.coords)
        if (canonical := _canonical_dim_name(str(name))) != name
    }
    da = da.rename(rename)
    missing = {"time", "lat", "lon"} - set(da.dims)
    if missing:
        raise ValueError(f"{variable_name} is missing required dimensions: {sorted(missing)}")
    return da.transpose("time", "lat", "lon").sortby(["time", "lat", "lon"])


def _select_metric_variable(ds, preferred_name: str):
    name = preferred_name if preferred_name in ds.data_vars else next(iter(ds.data_vars))
    return _canonicalize_data_array(ds[name].astype(float), str(name))


def _stage_paths(stage_root: Path) -> tuple[Path, Path, Path, Path]:
    local_obs = stage_root / "obs"
    local_model = stage_root / "model"
    local_out = stage_root / "output"
    local_fig = stage_root / "figure"
    for path in (local_obs, local_model, local_out, local_fig):
        path.mkdir(parents=True, exist_ok=True)
    return local_obs, local_model, local_out, local_fig


def _env_value(value) -> str:
    """generate_config.py json-decodes structured values such as onset_rule_params."""
    return json.dumps(value) if isinstance(value, dict) else str(value)


# focus_area reaches ROMP as the nc_mask _with_focus_mask writes from it.
# ref_model_source_id is resolved on the server to ref_model / ref_model_dir / ref_model_config.
_SETTINGS_NOT_FOR_ROMP = frozenset({"focus_area", "ref_model_source_id"})
# Keys formatted explicitly in _romp_env rather than stringified generically.
_STRUCTURED_ROMP_KEYS = frozenset(
    {
        "years",
        "years_clim",
        "verification_window_list",
        "tolerance_days_list",
        "day_bins",
        "onset_percentage_threshold",
        "mok",
        "fallback_date",
        "thresh_var",
    }
)


def _almanac_module(name: str):
    """A server module copied into the image under /almanac (see benchmark_image)."""
    import importlib
    import sys

    if "/almanac" not in sys.path:
        sys.path.insert(0, "/almanac")
    return importlib.import_module(name)


def _model_file_env(model_config: dict) -> dict:
    """The model files' units and dim names, as found when the source was registered."""
    env = {}
    if model_config.get("unit_cvt") is not None:
        env["ROMP_UNIT_CVT"] = repr(float(model_config["unit_cvt"]))
    # Parsed with the same restricted type the local runner renders, so both
    # runners hand ROMP only plain dim names.
    dims = _almanac_module("almanac_romp").parse_model_dims(model_config.get("forecast_dims"))
    if dims:
        env["ROMP_MODEL_DIMS"] = json.dumps(dims)
    return env


def _format_pairs_env(pairs) -> str:
    return " ".join(f"{int(start)},{int(end)}" for start, end in pairs)


def _format_ints_env(values) -> str:
    return ",".join(str(int(v)) for v in values)


def _format_month_day_env(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list | tuple) and len(value) == 2:
        return f"{int(value[0]):02d}-{int(value[1]):02d}"
    return str(value)


def _romp_env(
    config: dict,
    local_obs: Path,
    local_model: Path,
    local_out: Path,
    local_fig: Path,
    local_ref_model: Path | None = None,
) -> dict:
    romp_params = config.get("romp_params", {})
    dataset_config = config.get("dataset_config") or {}
    ref_model_config = config.get("ref_model_config") or {}
    almanac_romp = _almanac_module("almanac_romp")

    env = {
        **os.environ,
        **_model_file_env(config.get("model_config") or {}),
        "ROMP_OBS_DIR": str(local_obs),
        "ROMP_MODEL_DIR": str(local_model),
        "ROMP_MODEL_NAME": config["model_name"],
        "ROMP_DIR_OUT": str(local_out),
        "ROMP_DIR_FIG": str(local_fig),
    }

    if dataset_config.get("unit_cvt") is not None:
        env["ROMP_OBS_UNIT_CVT"] = repr(float(dataset_config["unit_cvt"]))

    if ref_model_config:
        ref_var = (
            ref_model_config.get("model_var")
            or romp_params.get("obs_var")
            or dataset_config.get("obs_var")
        )
        ref_pattern = (
            ref_model_config.get("file_pattern")
            or romp_params.get("obs_file_pattern")
            or dataset_config.get("obs_file_pattern")
        )
        ref_unit_cvt = ref_model_config.get("unit_cvt")
        ref_dims = almanac_romp.parse_model_dims(ref_model_config.get("forecast_dims"))
    else:
        ref_var = romp_params.get("obs_var") or dataset_config.get("obs_var")
        ref_pattern = romp_params.get("obs_file_pattern") or dataset_config.get("obs_file_pattern")
        ref_unit_cvt = dataset_config.get("unit_cvt")
        ref_dims = None

    if ref_var:
        env["ROMP_REF_MODEL_VAR"] = str(ref_var)
    if ref_pattern:
        env["ROMP_REF_MODEL_FILE_PATTERN"] = str(ref_pattern)
    if ref_unit_cvt is not None:
        env["ROMP_REF_MODEL_UNIT_CVT"] = repr(float(ref_unit_cvt))
    if ref_dims:
        env["ROMP_REF_MODEL_DIMS"] = json.dumps(ref_dims)

    if config.get("ref_model"):
        env["ROMP_REF_MODEL"] = str(config["ref_model"])
    if config.get("ref_model_dir"):
        env["ROMP_REF_MODEL_DIR"] = str(config["ref_model_dir"])

    for k, v in romp_params.items():
        if v is None or k in _SETTINGS_NOT_FOR_ROMP or k in _STRUCTURED_ROMP_KEYS:
            continue
        env[f"ROMP_{k.upper()}"] = _env_value(v)

    if local_ref_model is not None:
        env["ROMP_REF_MODEL_DIR"] = str(local_ref_model)

    if years := romp_params.get("years"):
        env["ROMP_YEARS"] = _format_ints_env(years)
    if years_clim := romp_params.get("years_clim"):
        env["ROMP_YEARS_CLIM"] = _format_ints_env(years_clim)

    max_forecast_day = int(romp_params.get("max_forecast_day") or 30)
    if max_forecast_day >= 15:
        default_windows, default_tolerances, default_bins = almanac_romp.default_lead_schedule(
            max_forecast_day
        )
    else:
        default_windows, default_tolerances, default_bins = None, None, None

    windows = (
        romp_params["verification_window_list"]
        if romp_params.get("verification_window_list") is not None
        else default_windows
    )
    if romp_params.get("tolerance_days_list") is not None:
        tolerances = romp_params["tolerance_days_list"]
    elif romp_params.get("verification_window_list") is not None:
        tolerances = tuple(3 if index == 0 else 5 for index in range(len(windows)))
    else:
        tolerances = default_tolerances
    day_bins = romp_params["day_bins"] if romp_params.get("day_bins") is not None else default_bins

    if windows is not None:
        env["ROMP_VERIFICATION_WINDOW_LIST"] = _format_pairs_env(windows)
    if tolerances is not None:
        env["ROMP_TOLERANCE_DAYS_LIST"] = _format_ints_env(tolerances)
    if day_bins is not None:
        env["ROMP_DAY_BINS"] = _format_pairs_env(day_bins)

    onset_pct = romp_params.get("onset_percentage_threshold")
    env["ROMP_ONSET_PERCENTAGE_THRESHOLD"] = str(float(onset_pct if onset_pct is not None else 0.5))

    if romp_params.get("mok") is not None:
        env["ROMP_MOK"] = _format_month_day_env(romp_params["mok"])
    if romp_params.get("fallback_date") is not None:
        env["ROMP_FALLBACK_DATE"] = _format_month_day_env(romp_params["fallback_date"])
    if romp_params.get("thresh_var") is not None:
        env["ROMP_THRESH_VAR"] = str(romp_params["thresh_var"])

    return env


def _patch_romp_config(config_path: str, env: dict) -> None:
    """Append region fields as a safety override after generate_config.py runs.

    generate_config.py already writes lat_min/lat_max/lon_min/lon_max and
    land_only/shp_only from env vars, but appending here ensures any future
    version mismatch doesn't silently fall back to wrong defaults.
    Last-assignment wins when ROMP exec()s the config file.
    """
    extra: list[str] = [
        "save_fig = False",
        "plot_spatial_far_mr_mae = False",
        "plot_heatmap_bss_auc = False",
        "plot_reliability = False",
        "plot_portrait = False",
        "plot_climatology_onset = False",
        "plot_panel_heatmap_error = False",
        "plot_panel_heatmap_skill = False",
        "plot_bar_bss_rpss_auc = False",
    ]

    for env_key, cfg_key in (
        ("ROMP_LAND_ONLY", "land_only"),
        ("ROMP_SHP_ONLY", "shp_only"),
    ):
        val = env.get(env_key)
        if val is not None:
            bool_val = "False" if str(val).lower() in ("false", "0", "no") else "True"
            extra.append(f"{cfg_key} = {bool_val}")

    for env_key, cfg_key in (
        ("ROMP_LAT_MIN", "lat_min"),
        ("ROMP_LAT_MAX", "lat_max"),
        ("ROMP_LON_MIN", "lon_min"),
        ("ROMP_LON_MAX", "lon_max"),
    ):
        val = env.get(env_key)
        if val is not None:
            extra.append(f"{cfg_key} = {float(val)!r}")

    with open(config_path, "a") as f:
        f.write("\n# Almanac runner overrides\n")
        for line in extra:
            f.write(line + "\n")


def _run_subprocess(cmd: list[str], env: dict) -> int:
    """Run `cmd`, echoing its stdout and stderr line by line through sys.stdout, and
    return its exit code. A child writes to the process's file descriptors, past any
    Python-level redirect, so without the echo its errors never reach the run log."""
    with subprocess.Popen(
        cmd,
        env={**env, "PYTHONUNBUFFERED": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as proc:
        for line in proc.stdout:
            sys.stdout.write(line)
    return proc.returncode


def _run_romp_entry(env: dict, local_out: Path) -> None:
    config_path = env.get("ROMP_CONFIG_PATH", "/tmp/romp_job.in")

    print("==> Generating config from environment...")
    gen_code = _run_subprocess(["python3", "/app/scripts/generate_config.py"], env=env)
    if gen_code != 0:
        raise RuntimeError(f"Config generation failed with code {gen_code}")

    _patch_romp_config(config_path, env)

    print("==> Starting ROMP...")
    romp_code = _run_subprocess(["momp-run", "-p", config_path], env=env)
    if romp_code not in (0, -11, 139):
        raise RuntimeError(f"ROMP exited with code {romp_code}")
    if romp_code in (-11, 139) and not any(local_out.iterdir()):
        raise RuntimeError("ROMP segfaulted with no output")


def _with_focus_mask(config: dict, local_obs: Path, mask_dir: Path) -> dict:
    """Write the area-of-interest mask on the staged obs grid and point nc_mask at it."""
    if not (config.get("romp_params") or {}).get("focus_area"):
        return config
    materialize_focus_mask = _almanac_module("focus_area").materialize_focus_mask
    return materialize_focus_mask({**config, "obs_dir": str(local_obs)}, mask_dir)


def _run_staged_benchmark(
    job_id: str,
    config: dict,
    local_obs: Path,
    local_model: Path,
    local_out: Path,
    local_fig: Path,
    local_ref_model: Path | None = None,
) -> None:
    config = _with_focus_mask(config, local_obs, local_out.parent)
    env = _romp_env(
        config, local_obs, local_model, local_out, local_fig, local_ref_model=local_ref_model
    )
    print(f"==> Running benchmark for {job_id}")
    print(f"    obs files: {sum(1 for _ in local_obs.iterdir())}")
    print(f"    model files: {sum(1 for _ in local_model.iterdir())}")
    if local_ref_model is not None:
        print(f"    ref_model files: {sum(1 for _ in local_ref_model.iterdir())}")
    _run_romp_entry(env, local_out)
    if config.get("compute_e2s_metrics"):
        try:
            metrics_code = _run_subprocess(["python3", "/almanac/extended_metrics.py"], env=env)
            if metrics_code != 0:
                raise RuntimeError(f"Rainfall verification metrics exited with code {metrics_code}")
        except Exception as exc:
            print(
                "WARNING: Rainfall verification metrics failed; "
                f"ROMP outputs are still available. Error: {exc}"
            )


def _write_gcp_credentials_from_secret() -> None:
    sa_json = os.environ["SERVICE_ACCOUNT_JSON"]
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write(sa_json)
        sa_key_path = f.name
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = sa_key_path


def _stage_benchmark_inputs(
    client,
    config: dict,
    local_obs: Path,
    local_model: Path,
    local_ref_model: Path | None = None,
) -> Path | None:
    romp_params = config.get("romp_params", {})
    dataset_config = config.get("dataset_config", {})

    if _uses_remote_obs(dataset_config):
        _fetch_remote_obs(dataset_config, romp_params, local_obs)
    else:
        obs_uri = config["obs_dir"]
        print(f"==> Staging obs from {obs_uri}")
        count = _stage_prefix(client, obs_uri, local_obs, "obs")
        print(f"    obs staged: {count} files")

    model_uri = config["model_dir"]
    # The files the run scores, by the same rule the scoring settings use.
    almanac_romp = _almanac_module("almanac_romp")
    scored = almanac_romp.model_file_names(config)
    print(f"==> Staging model from {model_uri}")
    count = _stage_prefix(
        client,
        model_uri,
        local_model,
        "model",
        _keep_all if scored is None else scored.__contains__,
    )
    print(f"    model staged: {count} files")

    ref_uri = config.get("ref_model_dir") or romp_params.get("ref_model_dir")
    if (
        ref_uri
        and isinstance(ref_uri, str)
        and ref_uri.startswith(("gs://", "s3://"))
        and ref_uri != config.get("obs_dir")
    ):
        target_dir = local_ref_model or (local_obs.parent / "ref_model")
        target_dir.mkdir(parents=True, exist_ok=True)
        ref_cfg = {
            **config,
            "model_config": config.get("ref_model_config") or {},
            "romp_params": {k: v for k, v in romp_params.items() if k != "file_pattern"},
        }
        ref_scored = almanac_romp.model_file_names(ref_cfg)
        print(f"==> Staging ref_model from {ref_uri}")
        ref_count = _stage_prefix(
            client,
            ref_uri,
            target_dir,
            "ref_model",
            _keep_all if ref_scored is None else ref_scored.__contains__,
        )
        print(f"    ref_model staged: {ref_count} files")
        return target_dir
    return None


def _upload_outputs_to_gcs(
    client,
    outputs_bucket: str,
    job_id: str,
    local_out: Path,
    local_fig: Path,
) -> None:
    from google.cloud.storage import transfer_manager

    if not outputs_bucket:
        raise ValueError("outputs_bucket is required for Modal production runs")
    print(f"==> Uploading outputs to gs://{outputs_bucket}/{job_id}/")
    out_bucket = client.bucket(outputs_bucket)
    for kind, local_dir in (("output", local_out), ("figure", local_fig)):
        files = [f.name for f in local_dir.iterdir() if f.is_file()]
        if not files:
            continue
        results = transfer_manager.upload_many_from_filenames(
            out_bucket,
            files,
            source_directory=str(local_dir),
            blob_name_prefix=f"{job_id}/{kind}/",
            worker_type="thread",
        )
        for name, upload_result in zip(files, results, strict=False):
            if isinstance(upload_result, Exception):
                print(f"  upload FAILED: {kind}/{name}: {upload_result}")
            else:
                print(f"  uploaded: {kind}/{name}")


def _upload_run_log_to_gcs(
    client,
    outputs_bucket: str,
    job_id: str,
    log_text: str,
) -> None:
    if not log_text or not outputs_bucket:
        if log_text and not outputs_bucket:
            _log("WARNING: outputs_bucket is empty; cannot upload run log")
        return
    bucket = client.bucket(outputs_bucket)
    bucket.blob(f"{job_id}/run.log").upload_from_string(
        log_text,
        content_type="text/plain",
    )
    _log(f"==> Uploaded run log to gs://{outputs_bucket}/{job_id}/run.log")


def _capture_output_files(local_out: Path, local_fig: Path) -> list[dict]:
    files: list[dict] = []
    for kind, local_dir in (("output", local_out), ("figure", local_fig)):
        for path in sorted(local_dir.iterdir()):
            if path.is_file():
                files.append(
                    {
                        "kind": kind,
                        "filename": path.name,
                        "data": path.read_bytes(),
                    }
                )
                print(f"  captured: {kind}/{path.name}")
    return files


if ENABLE_GCS_FUNCTIONS:

    @app.function(
        image=benchmark_image,
        cpu=(6, 12),
        memory=(16384, 32768),
        timeout=BENCHMARK_TIMEOUT_S,
        secrets=[gcp_secret] if gcp_secret is not None else [],
    )
    def run_benchmark(job_id: str, config: dict, outputs_bucket: str) -> None:
        """
        Unified benchmark runner: prepares obs (GCS or remote source), runs ROMP,
        computes extended metrics (RMSE, MAE, ACC, bias).

        Required secrets:
          gcp-service-account — SERVICE_ACCOUNT_JSON
        """
        import io as _io
        import sys
        import traceback
        from contextlib import redirect_stderr, redirect_stdout

        from google.cloud import storage as gcs

        log_buffer = _io.StringIO()
        client = None
        failure: Exception | None = None

        with (
            redirect_stdout(_LogTee(sys.stdout, log_buffer)),
            redirect_stderr(_LogTee(sys.stderr, log_buffer)),
        ):
            try:
                _write_gcp_credentials_from_secret()
                client = gcs.Client()
                local_obs, local_model, local_out, local_fig = _stage_paths(Path("/tmp/romp_stage"))

                local_ref_model = _stage_benchmark_inputs(client, config, local_obs, local_model)
                _run_staged_benchmark(
                    job_id,
                    config,
                    local_obs,
                    local_model,
                    local_out,
                    local_fig,
                    local_ref_model=local_ref_model,
                )
                _upload_outputs_to_gcs(client, outputs_bucket, job_id, local_out, local_fig)
                print("==> Done.")
            except Exception as exc:
                failure = exc
                traceback.print_exc()
            finally:
                if client is not None:
                    try:
                        _upload_run_log_to_gcs(
                            client, outputs_bucket, job_id, log_buffer.getvalue()
                        )
                    except Exception:
                        traceback.print_exc()

        if failure is not None:
            raise RuntimeError(
                f"Benchmark job {job_id} failed; see run.log for details: {failure}"
            ) from failure


@app.function(
    image=benchmark_image,
    cpu=(6, 12),
    memory=(16384, 32768),
    timeout=BENCHMARK_TIMEOUT_S,
)
def run_benchmark_local(
    job_id: str,
    config: dict,
    input_bundle: bytes,
    runtime_env: dict[str, str] | None = None,
) -> dict:
    """
    Run a benchmark from backend-supplied local inputs and return result files.

    This dev path intentionally avoids GCS and GCP secrets. It expects the
    backend to package local model files, plus local obs files, into a tarball
    with top-level `model/` and optional `obs/` directories. Remote-provider
    datasets (ERA5 ARCO) fetch their obs inside Modal.
    """
    import io as _io
    import sys
    import traceback
    from contextlib import redirect_stderr, redirect_stdout

    log_buffer = _io.StringIO()
    files: list[dict] = []

    try:
        with (
            redirect_stdout(_LogTee(sys.stdout, log_buffer)),
            redirect_stderr(_LogTee(sys.stderr, log_buffer)),
        ):
            romp_params = config.get("romp_params", {})
            dataset_config = config.get("dataset_config", {})
            if runtime_env:
                os.environ.update(
                    {key: value for key, value in runtime_env.items() if value is not None}
                )

            stage_root = Path(tempfile.mkdtemp(prefix=f"romp-local-{job_id}-"))
            local_obs, local_model = _extract_local_bundle(input_bundle, stage_root)
            local_out = stage_root / "output"
            local_fig = stage_root / "figure"
            for path in (local_obs, local_model, local_out, local_fig):
                path.mkdir(parents=True, exist_ok=True)

            if _uses_remote_obs(dataset_config):
                _fetch_remote_obs(dataset_config, romp_params, local_obs)

            _run_staged_benchmark(job_id, config, local_obs, local_model, local_out, local_fig)
            files = _capture_output_files(local_out, local_fig)

            print("==> Done.")
    except Exception as exc:
        traceback.print_exc(file=log_buffer)
        return {"ok": False, "error": str(exc), "log": log_buffer.getvalue(), "files": files}

    return {"ok": True, "log": log_buffer.getvalue(), "files": files}


# ---------------------------------------------------------------------------
# Sandboxed code execution
# ---------------------------------------------------------------------------

# Minimal image for sandboxed code: scientific Python stack only, no GCS credentials.
_sandbox_image = modal.Image.debian_slim().pip_install(
    "xarray", "numpy", "h5netcdf[h5py]", "scipy", "pandas", "matplotlib", "Pillow"
)


@app.function(
    image=_sandbox_image,
    cpu=1,
    memory=2048,
    timeout=120,
)
def run_code_sandbox(code: str) -> dict:
    """
    Run arbitrary Python code in an isolated sandbox with no network access.

    `code` must define a function:
        def compute() -> dict:
            ...

    Returns {"ok": true, "result": {...}, "artifacts": [...]} or
    {"ok": false, "error": "..."}.
    Available libraries: xarray, numpy, scipy, pandas, matplotlib.
    """
    return _run_generated_code(code, "compute()", timeout=90)


@app.function(
    image=romp_image,  # needs GCS to stage files
    cpu=2,
    memory=8192,
    timeout=300,
    secrets=[gcp_secret] if ENABLE_GCS_FUNCTIONS else [],
)
def run_code(job_id: str, outputs_bucket: str, code: str) -> dict:
    """
    Download NC output files for job_id from GCS, then run LLM-generated code
    in an isolated Modal Sandbox with no network access.

    `code` must define a function:
        def compute(nc_dir: str) -> dict:
            ...

    Returns {"ok": true, "result": {...}, "artifacts": [...]} or
    {"ok": false, "error": "..."}.
    """
    from google.cloud import storage as gcs
    from google.cloud.storage import transfer_manager

    # Authenticate — write SA key to a temp file for the GCS client, then
    # remove it before running user code so the subprocess can't read it.
    sa_json = os.environ["SERVICE_ACCOUNT_JSON"]
    sa_key_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write(sa_json)
            sa_key_path = f.name
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = sa_key_path

        client = gcs.Client()
        bucket = client.bucket(outputs_bucket)
        prefix = f"{job_id}/output/"
        nc_names = [
            blob.name[len(prefix) :]
            for blob in client.list_blobs(outputs_bucket, prefix=prefix)
            if blob.name.endswith(".nc")
        ]

        local_nc = Path("/tmp/sandbox_nc")
        local_nc.mkdir(parents=True, exist_ok=True)

        if nc_names:
            results = transfer_manager.download_many_to_path(
                bucket,
                nc_names,
                str(local_nc),
                blob_name_prefix=prefix,
                worker_type="thread",
            )
            for name, result in zip(nc_names, results, strict=False):
                if isinstance(result, Exception):
                    return {"ok": False, "error": f"Failed to download {name}: {result}"}

        if not nc_names:
            return {"ok": False, "error": "No NC output files found for this job"}
    finally:
        # Remove credentials from disk and environment before executing user code.
        if sa_key_path:
            Path(sa_key_path).unlink(missing_ok=True)
        os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)

    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"GOOGLE_APPLICATION_CREDENTIALS", "SERVICE_ACCOUNT_JSON"}
    }
    return _run_generated_code(
        code,
        f"compute({str(local_nc)!r})",
        extra_env=env,
        timeout=120,
    )
