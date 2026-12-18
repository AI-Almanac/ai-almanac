"""Modal app for live, on-demand AI weather model forecast generation.

Deploy with:
    modal deploy modal/forecasts_app.py

After deploying, or whenever a model's upstream weights change, warm the
weight cache once per model-group environment so real forecast jobs never pay
for the download inline (each has its own image — see INFERENCE_IMAGES):
    modal run modal/forecasts_app.py::warm_model_weights_base
    modal run modal/forecasts_app.py::warm_model_weights_aifs2
    modal run modal/forecasts_app.py::warm_model_weights_aifs2ens

To try a season end-to-end with this checkout before deploying (see
smoke_season_forecast):
    modal run --env staging modal/forecasts_app.py::smoke_season_forecast --reset

run_forecast executes a forecast job's season plan: each blend member's AI
weather model (from server/config/forecast_models.yaml) is rolled out with
earth2studio across its planned issue dates, and the season is scored against
the trained blend by the almanac-blending app.

Shares the (job_id, config, outputs_bucket) signature with run_benchmark and
run_blend so the platform's ModalRunner dispatches it identically.

This file is intentionally thin: the planning, earth2studio inference, store,
and season assembly logic lives in
`ai_almanac.server.services.forecast_pipeline` (a self-contained module with
no Modal dependency), bundled into the image as a single file and imported
directly. The exact same module also runs inside the local `forecast` pixi
environment (see envs/forecast_entrypoint.py) — this file only adds the
Modal-specific plumbing: GPU/image selection, the CPU/GPU split, the weights
Volume, GCS credentials, and cross-app calls.

Secrets required:
    modal secret create gcp-service-account SERVICE_ACCOUNT_JSON="$(cat key.json)"
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import modal

APP_NAME = "almanac-forecasts"
GCP_SECRET_NAME = "gcp-service-account"
_REPO_ROOT = Path(__file__).resolve().parents[1]
FORECAST_MODELS_YAML = _REPO_ROOT / "src/ai_almanac/server/config/forecast_models.yaml"
FORECAST_PIPELINE_PY = _REPO_ROOT / "src/ai_almanac/server/services/forecast_pipeline.py"

app = modal.App(APP_NAME)

# Two unrelated things share this volume, at different subtrees:
#  - /cache/season-forecasts: the trajectory store for jobs that name no GCS
#    bucket — in practice only smoke tests (see _VOLUME_STORE).
#  - /cache/earth2studio: downloaded model weights (EARTH2STUDIO_CACHE below).
#    A few GB per model, well under Modal's per-volume soft limit, and never
#    cleaned up — see warm_model_weights. Baking weights into the image was
#    the other option, but it forces a full re-download on every deploy that
#    touches an earlier image layer (e.g. forecast_pipeline.py); a volume
#    decouples the weight cache from code changes entirely.
forecast_volume = modal.Volume.from_name("earth2studio-cache", create_if_missing=True)

gcp_secret = modal.Secret.from_name(GCP_SECRET_NAME)

# One inference image per model-group environment — the AIFS families pin
# incompatible anemoi-models versions and can't share one image (see
# forecast.pixi.toml). A model's `env` field in forecast_models.yaml selects
# which image runs it; keep these extras in sync with that manifest.
_INFERENCE_EXTRAS = {
    "base": ["aifs", "aifsens", "data", "fuxi", "gencast", "graphcast"],
    "aifs2": ["aifs2", "data"],
    "aifs2ens": ["aifs2ens", "data"],
}


# Keep in sync with src/ai_almanac/envs/forecast.pixi.toml.
EARTH2STUDIO_VERSION = "1.0.0"
# The graphcast/gencast extras require weathernext, which is not on PyPI;
# earth2studio's own uv sources name this rev, but installers never read a
# dependency's sources. uv also refuses weathernext's own git dependency unless
# it is named directly.
WEATHERNEXT_REQUIREMENTS = (
    "weathernext @ git+https://github.com/google-deepmind/weathernext.git"
    "@9c034db1ff412d5db6cbe6bb0c5c9afc5a267719",
    "gdm-xarray-jax @ git+https://github.com/google-deepmind/xarray_jax.git@v0.1.1",
)


def _earth2studio_requirements(extras: list[str]) -> list[str]:
    requirements = [f"'earth2studio[{','.join(extras)}]=={EARTH2STUDIO_VERSION}'"]
    if {"gencast", "graphcast"} & set(extras):
        requirements += [f"'{requirement}'" for requirement in WEATHERNEXT_REQUIREMENTS]
    return requirements


def _inference_image(extras: list[str]) -> modal.Image:
    return (
        modal.Image.from_registry("nvcr.io/nvidia/pytorch:25.12-py3")
        .env({"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
        .apt_install(
            "git",
            "make",
            "curl",
            "cmake",
            "python3-dev",
            "libeccodes-tools",
            "libeccodes-dev",
        )
        .run_commands(
            "python -m pip install --upgrade uv",
            "unset PIP_CONSTRAINT && uv pip install --system --break-system-packages "
            + " ".join(_earth2studio_requirements(extras)),
            "unset PIP_CONSTRAINT && uv pip install --system --break-system-packages "
            "google-cloud-storage numpy 'xarray<=2026.2.0' zarr gcsfs 'h5netcdf[h5py]' onnxruntime-gpu pyyaml",
        )
        .add_local_file(FORECAST_MODELS_YAML, "/almanac/forecast_models.yaml")
        .add_local_file(FORECAST_PIPELINE_PY, "/almanac/forecast_pipeline.py")
        .add_local_python_source("ai_almanac_tools")
    )


INFERENCE_IMAGES = {env: _inference_image(extras) for env, extras in _INFERENCE_EXTRAS.items()}

# CPU work: orchestration, the store sweep, and season assembly.
cpu_image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "dask",
        "google-cloud-storage",
        "gcsfs",
        "h5netcdf[h5py]",
        # Same pin as earth2studio, so season assembly picks the same netCDF
        # engine here as it did in the inference image.
        "netCDF4<1.7.3",
        "numpy",
        "xarray<=2026.2.0",
        "zarr",
        "pyyaml",
        # Lets this image rebuild a GPU container's exception, so a failed
        # rollout reports its own message instead of a deserialization error.
        "tblib",
    )
    .add_local_file(FORECAST_MODELS_YAML, "/almanac/forecast_models.yaml")
    .add_local_file(FORECAST_PIPELINE_PY, "/almanac/forecast_pipeline.py")
    .add_local_python_source("ai_almanac_tools")
)


_BUNDLED_PIPELINE_PY = Path("/almanac/forecast_pipeline.py")


def _load_pipeline(path: Path = _BUNDLED_PIPELINE_PY):
    """Load forecast_pipeline.py by explicit path — the container has no
    `ai_almanac` package installed, only this one file, bundled at `path`, and
    the `ai_almanac_tools` package it crops with.

    The module is registered in sys.modules before it runs: dataclasses resolve
    its string annotations through sys.modules, so an unregistered module fails
    on its first @dataclass. The first load wins; later calls return it whatever
    `path` they pass.
    """
    if (loaded := sys.modules.get("forecast_pipeline")) is not None:
        return loaded
    spec = importlib.util.spec_from_file_location("forecast_pipeline", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[spec.name]
        raise
    return module


# ---------------------------------------------------------------------------
# GCS plumbing — mirrors modal/blending_app.py's helpers.
# ---------------------------------------------------------------------------


class _LogTee:
    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for stream in self._streams:
            stream.write(data)

    def flush(self):
        for stream in self._streams:
            with contextlib.suppress(Exception):
                stream.flush()


def _write_gcp_credentials_from_secret() -> None:
    sa_json = os.environ["SERVICE_ACCOUNT_JSON"]
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write(sa_json)
        sa_key_path = f.name
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = sa_key_path


# A global season's store is ~1,600 small objects; one at a time takes minutes.
# The storage client's connection pool holds 10, so more threads only churn it.
_MAP_UPLOADS = 10


def _publish_season_file(bucket, job_id: str, member: str, season_path: Path) -> None:
    """Publish a member's raw season NetCDF beside the job's other outputs,
    streamed from disk so a global season never sits in memory."""
    name = f"{job_id}/output/{_load_pipeline().season_output_name(member)}"
    bucket.blob(name).upload_from_filename(str(season_path), content_type="application/x-netcdf")
    print(f"  uploaded: {name}", flush=True)


def _publish_season_map(bucket, job_id: str, member: str, season_path: Path) -> None:
    """Write the member's rainfall map store where the server serves it from, so
    the raw rainfall view never builds a large season itself. The map is derived
    from the published season, so failing to write it never fails the season: a
    store left without its root is one the server builds (or declines) on first read."""
    from ai_almanac_tools.maps.store import publish_season_store

    def upload(name: str, data: bytes) -> None:
        bucket.blob(f"{job_id}/derived/{name}").upload_from_string(data)

    try:
        count = publish_season_store(season_path, member, upload, concurrency=_MAP_UPLOADS)
    except Exception as exc:  # noqa: BLE001
        print(f"  no map store for {member}: {exc}", flush=True)
        traceback.print_exc()
        return
    print(f"  map store: {member} ({count} objects)", flush=True)


def _upload_run_log_to_gcs(client, outputs_bucket: str, job_id: str, text: str) -> None:
    if not text or not outputs_bucket:
        return
    client.bucket(outputs_bucket).blob(f"{job_id}/run.log").upload_from_string(
        text, content_type="text/plain"
    )


_BUNDLED_MODELS_YAML = Path("/almanac/forecast_models.yaml")


def _load_model_registry() -> dict:
    """The model registry as this process sees it: bundled inside a container,
    the checkout's copy when deploying or testing from the repo."""
    import yaml

    path = _BUNDLED_MODELS_YAML if _BUNDLED_MODELS_YAML.is_file() else FORECAST_MODELS_YAML
    return yaml.safe_load(path.read_text())


def _gpu_for_memory(gb: int) -> str:
    if gb in (40, 48, 80):
        return "A100-40GB" if gb == 40 else "A100-80GB"
    raise ValueError(f"No forecast GPU configured for {gb} GB")


# Use the bundled registry, never a GPU name from a submitted or saved job.
_MODELS = {entry["id"]: entry for entry in _load_model_registry()["models"]}


def _rollout_gpu(run) -> str:
    entry = _MODELS.get(run.model.registry_id, {})
    if run.model.ensemble and run.model.ensemble.batch_size > 1:
        return "A100-80GB"
    return _gpu_for_memory(entry.get("gpu_memory_gb", 80))


def _warming_gpu(env: str) -> str:
    return _gpu_for_memory(
        max(
            entry.get("gpu_memory_gb", 80)
            for entry in _MODELS.values()
            if entry.get("env", "base") == env
        )
    )


# ---------------------------------------------------------------------------
# Modal functions
# ---------------------------------------------------------------------------


def _warm_model_weights_impl(env_name: str) -> None:
    os.environ.setdefault("EARTH2STUDIO_CACHE", "/cache/earth2studio")
    os.environ.setdefault("XDG_CACHE_HOME", "/cache")

    pipeline = _load_pipeline()
    registry = _load_model_registry()
    for entry in registry.get("models") or []:
        if entry.get("env", "base") != env_name:
            continue
        model_class = entry["earth2studio_class"]
        print(f"==> Warming weights: {model_class}")
        pipeline.load_model(model_class)
    print("==> Committing volume")
    t0 = time.perf_counter()
    forecast_volume.commit()
    print(f"==> Weight cache warmed; volume commit took {time.perf_counter() - t0:.1f}s")


# Per-env weight-warming functions, one per image. Defined in a module-level
# loop rather than a factory: Modal requires @app.function targets in global
# scope (a def inside a module-level for loop qualifies; one inside a helper
# function does not). Warming dispatches by registered name, via `modal run
# ...::warm_model_weights_<env>`, so nothing needs the Python handles.
for _env, _image in INFERENCE_IMAGES.items():

    @app.function(
        name=f"warm_model_weights_{_env}",
        image=_image,
        gpu=_warming_gpu(_env),
        cpu=(8, 16),
        memory=(32768, 65536),
        timeout=7200,
        volumes={"/cache": forecast_volume},
    )
    def warm_model_weights(env_name: str = _env) -> None:
        _warm_model_weights_impl(env_name)


# Volume-backed trajectory store, used when a job names no GCS bucket. Deployed
# jobs always name one, so in practice this holds only smoke-test rollouts.
_VOLUME_STORE = Path("/cache/season-forecasts")


def _trajectory_store(config: dict) -> str:
    """Root of the shared trajectory store: the GCS data bucket when the job
    names one, otherwise this app's Volume."""
    cache_bucket = (config.get("gcs_cache_bucket") or "").strip()
    if cache_bucket:
        _write_gcp_credentials_from_secret()
        return f"gs://{cache_bucket}/season-forecasts"
    return str(_VOLUME_STORE)


def _season_plan(pipeline, config: dict):
    """The job's frozen season plan (see forecast_pipeline.SeasonPlan): which
    model each member runs, on which issue dates, to which horizon."""
    plan = pipeline.SeasonPlan.parse(config.get("season_plan"))
    pipeline.refuse_init_sources_the_registry_rules_out(plan, _load_model_registry())
    return plan


def _pipeline_here():
    """forecast_pipeline as this process sees it: the checkout's copy when
    deploying or testing from the repo, the bundled copy inside a container."""
    return _load_pipeline(
        FORECAST_PIPELINE_PY if FORECAST_PIPELINE_PY.is_file() else _BUNDLED_PIPELINE_PY
    )


# Each image and GPU size has its own container cap. Jobs sharing one
# combination can each wait on the other's chunks.
DATES_PER_ROLLOUT = _pipeline_here().DATES_PER_ROLLOUT
MAX_PARALLEL_ROLLOUTS = _pipeline_here().MAX_PARALLEL_ROLLOUTS

# Each season function waits on the ones it calls, so each ceiling must outlast
# them plus its own work, or a long cold season is killed from above.
ROLLOUT_TIMEOUT_S = 6 * 3600  # one chunk on one GPU
# The rollout phase waits on every chunk, including those queued behind the
# cap. Waiting costs a fraction of a CPU, so it gets as many full-length rounds
# as Modal's 24 h ceiling leaves room for: a cold ensemble season is ~45
# one-date chunks per model (~4 rounds of ~1.5 h each).
ROLLOUT_ROUNDS_PER_PHASE = 3
ROLLOUTS_PHASE_TIMEOUT_S = ROLLOUT_ROUNDS_PER_PHASE * ROLLOUT_TIMEOUT_S
ASSEMBLE_TIMEOUT_S = 3600
FORECAST_TIMEOUT_S = ROLLOUTS_PHASE_TIMEOUT_S + ASSEMBLE_TIMEOUT_S + 30 * 60  # + scoring


def _season_rollouts_impl(member: str, config: dict, issue_dates: list[str]) -> None:
    """Roll one member's model out for the given issue dates, writing each
    trajectory to the store. The only season step that needs a GPU."""
    os.environ.setdefault("EARTH2STUDIO_CACHE", "/cache/earth2studio")
    os.environ.setdefault("XDG_CACHE_HOME", "/cache")
    # Data-source temp downloads go to container disk, not the weights Volume
    # (earth2studio.data.utils.datasource_cache_root reads this variable).
    os.environ.setdefault("EARTH2STUDIO_DATA_CACHE", "/tmp/earth2studio-data")

    pipeline = _load_pipeline()
    plan = _season_plan(pipeline, config)
    run = plan.run(member)
    key = plan.key(run)
    store = _trajectory_store(config)
    # Another job for the same model may have stored some of these dates since
    # the caller swept; one more listing keeps the GPU off work already done.
    _refresh_volume_store(store)
    requested = [datetime.fromisoformat(d).date() for d in issue_dates]
    missing = pipeline.unstored_issue_dates(store, key, requested)
    if len(missing) < len(requested):
        print(
            f"==> [{member}] {len(requested) - len(missing)} date(s) were stored meanwhile; "
            f"rolling out {len(missing)}",
            flush=True,
        )
    from ai_almanac_tools.gpu_usage import measure_rollout

    if not missing:
        return
    scratch_root = Path(tempfile.mkdtemp(prefix=f"season-rollouts-{member}-"))
    try:
        with measure_rollout(key.model_id, key.lead_day, len(missing)):
            pipeline.roll_out_issue_dates(run, key, missing, scratch_root, store)
    except BaseException:
        # Keep the dates already rolled out on a Volume-backed store, without
        # letting a failed commit replace the rollout's own error. A hard kill
        # (timeout, preemption) skips this; the GCS store is durable per date.
        try:
            _commit_volume(member)
        except Exception:
            traceback.print_exc()
        raise
    _commit_volume(member)


def _commit_volume(member: str) -> None:
    print(f"==> [{member}] Committing volume (model weights, volume-backed store)")
    t0 = time.perf_counter()
    forecast_volume.commit()
    print(f"==> [{member}] Volume commit done in {time.perf_counter() - t0:.1f}s")


# Per-env variants, module-level loop for the same global-scope reason as the
# inference/warm functions above; roll_out_missing_dates spawns these by env.
SEASON_ROLLOUT_FNS = {}
for _env, _image in INFERENCE_IMAGES.items():
    for _gpu in ("A100-40GB", "A100-80GB"):
        _suffix = "_40gb" if _gpu == "A100-40GB" else ""

        @app.function(
            name=f"run_season_rollouts_{_env}{_suffix}",
            image=_image,
            gpu=_gpu,
            cpu=(8, 16),
            memory=(32768, 65536),
            timeout=ROLLOUT_TIMEOUT_S,
            max_containers=MAX_PARALLEL_ROLLOUTS,
            secrets=[gcp_secret],
            volumes={"/cache": forecast_volume},
        )
        def run_season_rollouts(member: str, config: dict, issue_dates: list[str]) -> None:
            _season_rollouts_impl(member, config, issue_dates)

        SEASON_ROLLOUT_FNS[_env, _gpu] = run_season_rollouts


def _rollout_function(run, gpu):
    """The GPU rollout function for the image a run's model needs."""
    try:
        return SEASON_ROLLOUT_FNS[run.model.env, gpu]
    except KeyError:
        raise ValueError(
            f"{run.member} runs in environment {run.model.env!r}, which has no rollout "
            f"image; known: {sorted(INFERENCE_IMAGES)}"
        ) from None


def _cuda_out_of_memory(exc: Exception) -> bool:
    message = str(exc).lower()
    if "resource_exhausted" in message and "out of memory" in message:
        return True
    if "failed to allocate memory" in message and ("cuda" in message or "onnxruntime" in message):
        return True
    return any(
        code in message
        for code in (
            "cuda out of memory",
            "cuda_error_out_of_memory",
            "cudaerrormemoryallocation",
            "cuda error: out of memory",
            "cuda failure 2: out of memory",
        )
    )


def _refresh_volume_store(store: str) -> None:
    """See the Volume as other containers last committed it, when it holds the
    store: a reused warm container otherwise sweeps a stale view."""
    if not store.startswith("gs://"):
        forecast_volume.reload()


def _warn_if_chunks_outrun_the_phase(plan, chunks) -> None:
    """ROLLOUTS_PHASE_TIMEOUT_S allows ROLLOUT_ROUNDS_PER_PHASE full-length
    rounds of MAX_PARALLEL_ROLLOUTS containers per image. More chunks than that
    still run, but slow ones could outlast the phase; say so up front so a
    timeout is easy to explain."""
    from collections import Counter

    runs = (plan.run(chunk.member) for chunk in chunks)
    per_image = Counter((run.model.env, _rollout_gpu(run)) for run in runs)
    capacity = ROLLOUT_ROUNDS_PER_PHASE * MAX_PARALLEL_ROLLOUTS
    crowded = {env: n for env, n in per_image.items() if n > capacity}
    if crowded:
        print(
            f"==> warning: chunks per image and GPU {crowded} exceed {ROLLOUT_ROUNDS_PER_PHASE} "
            f"rounds of {MAX_PARALLEL_ROLLOUTS} containers; slow ones may outlast the "
            "rollout phase",
            flush=True,
        )


@app.function(
    image=cpu_image,
    cpu=(0.25, 1),
    memory=1024,
    timeout=ROLLOUTS_PHASE_TIMEOUT_S,
    secrets=[gcp_secret],
    volumes={"/cache": forecast_volume},
)
def roll_out_missing_dates(config: dict) -> dict[str, str]:
    """Roll out every issue date the job's plan needs and the store lacks,
    spread over parallel GPU containers. Returns {member: error} for members
    whose store key had a chunk fail; every other member's season is stored.

    Runs on CPU: one store sweep per key, then chunk_rollouts decides the GPU
    containers. A fully stored season spawns none.
    """
    pipeline = _load_pipeline()
    plan = _season_plan(pipeline, config)
    store = _trajectory_store(config)
    _refresh_volume_store(store)

    missing_by_key = {}
    for key, issue_dates in plan.dates_by_key().items():
        missing = pipeline.unstored_issue_dates(store, key, list(issue_dates))
        print(f"==> [{key.model_id}] {len(issue_dates) - len(missing)}/{len(issue_dates)} stored")
        if missing:
            missing_by_key[key] = missing
    chunks = pipeline.chunk_rollouts(plan, missing_by_key, DATES_PER_ROLLOUT)
    print(f"==> Rolling out on {len(chunks)} GPU container(s)", flush=True)
    _warn_if_chunks_outrun_the_phase(plan, chunks)

    # Resolve every chunk's image first, so a bad env spawns nothing.
    targets = []
    for chunk in chunks:
        run = plan.run(chunk.member)
        gpu = _rollout_gpu(run)
        targets.append((chunk, gpu, _rollout_function(run, gpu)))
    pending = []
    failed_keys: dict = {}
    try:
        for chunk, gpu, rollout in targets:
            dates = [d.isoformat() for d in chunk.issue_dates]
            pending.append((chunk, gpu, rollout.spawn(chunk.member, config, dates)))
        while pending:
            chunk, gpu, call = pending[0]
            try:
                call.get()
            except Exception as exc:
                if gpu == "A100-40GB" and _cuda_out_of_memory(exc):
                    # The new container rechecks the store, so it skips completed dates.
                    print(f"==> [{chunk.member}] Retrying remaining dates on an 80 GB A100")
                    retry = _rollout_function(plan.run(chunk.member), "A100-80GB")
                    dates = [d.isoformat() for d in chunk.issue_dates]
                    pending.append((chunk, "A100-80GB", retry.spawn(chunk.member, config, dates)))
                    pending.pop(0)
                    continue
                dates = ", ".join(d.isoformat() for d in chunk.issue_dates)
                # The GPU container's own log lives in Modal; name the chunk here.
                print(f"==> [{chunk.member}] rollout chunk failed ({dates}): {exc!r}")
                failed_keys.setdefault(
                    plan.key(plan.run(chunk.member)), f"{pipeline.failure_reason(exc)} ({dates})"
                )
                traceback.print_exc()
            pending.pop(0)
    finally:
        # If this phase dies (an error, an interrupt), stop the GPUs still running.
        for _, _, call in pending:
            call.cancel()
    _refresh_volume_store(store)
    return {
        run.member: failed_keys[plan.key(run)] for run in plan.runs if plan.key(run) in failed_keys
    }


_SEASON_CONTAINER = dict(
    image=cpu_image,
    cpu=(1, 2),
    # Assembly writes one issue date at a time, and a global season's map store
    # (~1 GB) is built one issue date at a time too.
    memory=(4096, 32768),
    timeout=ASSEMBLE_TIMEOUT_S,
    secrets=[gcp_secret],
    volumes={"/cache": forecast_volume},
)


@app.function(**_SEASON_CONTAINER)
def publish_season(job_id: str, member: str, config: dict, outputs_bucket: str) -> bytes | None:
    """Assemble one member's season and publish it with its rainfall map. Returns
    the season's bundle only when a blend scores it: a scored season is cropped
    to the blend's training area, so it stays small enough to hand on. A blend's
    deliverable is its blended forecast, so publishing its raw season is a bonus
    whose failure is only logged."""
    pipeline = _load_pipeline()
    scored = pipeline.scores_against_blend(config)
    season_path = _assemble_member_season(pipeline, job_id, member, config)
    try:
        _publish_season(job_id, member, season_path, outputs_bucket)
    except Exception:
        if not scored:
            raise
        traceback.print_exc()
    return pipeline.bundle_files([season_path]) if scored else None


def _publish_season(job_id: str, member: str, season_path: Path, outputs_bucket: str) -> None:
    from google.cloud import storage as gcs

    _write_gcp_credentials_from_secret()
    bucket = gcs.Client().bucket(outputs_bucket)
    # The file upload waits on the network and the map build on the CPU.
    with ThreadPoolExecutor(1) as uploads:
        season_file = uploads.submit(_publish_season_file, bucket, job_id, member, season_path)
        _publish_season_map(bucket, job_id, member, season_path)
        season_file.result()


def _assemble_member_season(pipeline, job_id: str, member: str, config: dict) -> Path:
    """One member's season NetCDF, assembled from the store on this container's disk."""
    plan = _season_plan(pipeline, config)
    run = plan.run(member)
    key = plan.key(run)
    store = _trajectory_store(config)
    _refresh_volume_store(store)
    missing = pipeline.unstored_issue_dates(store, key, list(run.issue_dates))
    if missing:
        raise RuntimeError(
            f"{member} has no stored trajectory for {[d.isoformat() for d in missing]}"
        )
    stage_root = Path(tempfile.mkdtemp(prefix=f"season-{job_id}-{member}-"))
    return pipeline.assemble_season_netcdf(
        store, key, run, stage_root / "scratch", stage_root / f"{plan.season}.nc"
    )


def _publish_seasons(
    job_id: str, plan, config: dict, outputs_bucket: str, failures: dict[str, str]
) -> dict[str, bytes | None]:
    """Roll out what the store lacks, then assemble and publish every member in
    parallel: {member: its bundle, when scored}. Records each failure in
    `failures`; any failed rollout skips assembly."""
    try:
        rollout_failures = roll_out_missing_dates.remote(config)
    except Exception as exc:
        failures["rollouts"] = str(exc)
        traceback.print_exc()
        return {}
    for member, error in rollout_failures.items():
        # The GPU container's own log stays in Modal; put its reason in this one.
        print(f"==> {member} (season) failed: {error}")
        failures[f"{member} (season)"] = error
    if rollout_failures:
        # Scoring needs every member, so assembling the rest would be wasted.
        return {}

    calls = {
        run.member: publish_season.spawn(job_id, run.member, config, outputs_bucket)
        for run in plan.runs
    }
    published = {}
    for member, call in calls.items():
        try:
            published[member] = call.get()
        except Exception as exc:
            failures[f"{member} (season)"] = str(exc)
            traceback.print_exc()
    return published


def _score_against_blend(
    job_id: str,
    config: dict,
    plan,
    bundles: dict[str, bytes],
    outputs_bucket: str,
    failures: dict[str, str],
) -> None:
    try:
        print("==> Scoring live season against the trained blend")
        modal.Function.from_name("almanac-blending", "score_live_forecast_bundle").remote(
            job_id,
            {
                **config["blend_config_snapshot"],
                "gcs_cache_bucket": config.get("gcs_cache_bucket"),
            },
            bundles,
            plan.season,
            outputs_bucket,
        )
    except Exception as exc:
        failures["blend_scoring"] = str(exc)
        traceback.print_exc()


@app.function(
    image=cpu_image,
    cpu=(0.25, 1),
    memory=1024,
    timeout=FORECAST_TIMEOUT_S,
    secrets=[gcp_secret],
)
def run_forecast(job_id: str, config: dict, outputs_bucket: str) -> None:
    """Build every model's season, score it against the trained blend when the
    forecast has one, publish each model's raw season, and publish a run.log.

    Two phases: roll out the store's missing issue dates across parallel GPU
    containers (roll_out_missing_dates), then assemble each member's season on
    CPU in parallel, each publishing its season and rainfall map (publish_season).

    Shares the (job_id, config, outputs_bucket) signature with run_benchmark
    and run_blend so the platform's ModalRunner dispatches it the same way.
    """
    from contextlib import redirect_stderr, redirect_stdout

    from google.cloud import storage as gcs

    log_buffer = io.StringIO()
    client = None

    with (
        redirect_stdout(_LogTee(sys.stdout, log_buffer)),
        redirect_stderr(_LogTee(sys.stderr, log_buffer)),
    ):
        try:
            _write_gcp_credentials_from_secret()
            client = gcs.Client()
        except Exception:
            traceback.print_exc()

        failures: dict[str, str] = {}
        pipeline = _load_pipeline()
        scored = pipeline.scores_against_blend(config)
        plan = None
        if client is None and not scored:
            # Without a blend the raw seasons are the only deliverable, and they
            # cannot be published, so no GPU time is spent producing them.
            failures["season_upload"] = (
                "Cloud Storage could not be reached, so the season could not be published"
            )
        else:
            try:
                plan = _season_plan(pipeline, config)
            except ValueError as exc:
                failures["season_plan"] = str(exc)
                traceback.print_exc()

        # The raw short-lead map deliverable was dropped (D1): its rollout is
        # already contained in the season loop's latest issue date.
        if plan is not None:
            members = [run.member for run in plan.runs]
            print(f"==> Running season-long inference: {members}")
            published = _publish_seasons(job_id, plan, config, outputs_bucket, failures)

            missing = [member for member in members if member not in published]
            if missing:
                print(f"==> Skipping scoring; missing season data for {missing}")
            elif scored:
                _score_against_blend(job_id, config, plan, published, outputs_bucket, failures)

        if client is not None:
            try:
                _upload_run_log_to_gcs(client, outputs_bucket, job_id, log_buffer.getvalue())
            except Exception:
                traceback.print_exc()

    if failures:
        raise RuntimeError(
            f"Forecast job {job_id} failed for model(s) {sorted(failures)}; "
            f"see run.log for details: {failures}"
        )


# ---------------------------------------------------------------------------
# Smoke test: run the season pipeline from a laptop before deploying.
# ---------------------------------------------------------------------------

# The local entrypoint needs nothing beyond the modal client, so it runs from a
# standalone `modal` install; registry checks happen inside the containers.

# Ethiopia's bbox from server/config/regions.yaml (lat_min,lat_max,lon_min,
# lon_max) — small enough that the returned bundle stays a few MB.
_SMOKE_BOUNDS = "3,15,33,48"


@app.function(image=cpu_image, timeout=600, volumes={"/cache": forecast_volume})
def reset_volume_store(model_id: str, init_source: str) -> None:
    """Delete one model's volume-backed trajectories so the next smoke run
    starts cold. Never touches the GCS store deployed jobs use."""
    import shutil

    registry_ids = {entry["id"] for entry in _load_model_registry().get("models") or []}
    if model_id not in registry_ids:
        raise ValueError(f"Unknown model {model_id!r}; choose one of {sorted(registry_ids)}")
    init_sources = _load_pipeline().INIT_SOURCES
    if init_source not in init_sources:
        raise ValueError(
            f"Unknown init source {init_source!r}; choose one of {sorted(init_sources)}"
        )
    forecast_volume.reload()
    shutil.rmtree(_VOLUME_STORE / model_id / init_source, ignore_errors=True)
    forecast_volume.commit()


@app.function(image=cpu_image, timeout=600)
def plan_smoke_season(
    model_id: str,
    archive_metadata: dict,
    season_start: str,
    init_source: str,
    max_issue_dates: int,
    lead_days: int,
) -> dict:
    """A one-member season plan built the way submission builds one, from the
    bundled registry and archive metadata given on the command line."""
    pipeline = _load_pipeline()
    try:
        plan = _smoke_season_plan(
            pipeline,
            model_id,
            archive_metadata,
            season_start,
            init_source,
            max_issue_dates,
            lead_days,
        )
    except pipeline.PlanError as exc:
        # PlanError lives in the path-loaded pipeline module, which the local
        # client can't import to unpickle; a builtin keeps the message intact.
        raise ValueError(str(exc)) from None
    return plan.to_dict()


def _smoke_season_plan(
    pipeline, model_id, archive_metadata, season_start, init_source, max_issue_dates, lead_days
):
    entry = next(
        (e for e in _load_model_registry().get("models") or [] if e["id"] == model_id), None
    )
    if entry is None:
        raise pipeline.PlanError(f"Unknown forecast model id: {model_id!r}")
    today = datetime.now(UTC).date()
    return pipeline.plan_season(
        {
            model_id: (
                pipeline.ForecastModel.parse(entry),
                pipeline.ArchiveLayout.parse(archive_metadata),
            )
        },
        season=today.year,
        season_start_month_day=season_start,
        init_source=init_source,
        today=today,
        max_issue_dates=max_issue_dates,
        lead_day=lead_days,
    )


@app.function(**_SEASON_CONTAINER)
def publish_smoke_season(job_id: str, member: str, config: dict) -> dict:
    """What publish_season does with one member, minus the uploads: assemble the
    season and build its map store, then report their sizes, the season's shape
    and value range, and this container's peak memory, for eyeballing."""
    import resource

    import xarray as xr
    from ai_almanac_tools.maps.store import publish_season_store

    pipeline = _load_pipeline()
    season_path = _assemble_member_season(pipeline, job_id, member, config)
    with xr.open_dataset(season_path, chunks={"time": 1}) as ds:
        tp = ds["tp"]
        _, lon = pipeline.lat_lon_names(tp)
        report = {
            "season file": f"{season_path.stat().st_size / 1e6:.1f} MB",
            "dims": dict(tp.sizes),
            "issue_dates": [str(t)[:10] for t in tp["time"].values],
            "longitudes": f"{float(tp[lon].min())} .. {float(tp[lon].max())}",
            "min": float(tp.min()),
            "max": float(tp.max()),
            "nan_fraction": float(tp.isnull().mean()),
        }
    map_bytes: list[int] = []
    count = publish_season_store(season_path, member, lambda _, data: map_bytes.append(len(data)))
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
    return report | {
        "map store": f"{count} objects, {sum(map_bytes) / 1e6:.1f} MB",
        "peak memory": f"{peak_gb:.2f} GB",
    }


def _parse_bounds(bounds: str) -> dict | None:
    if bounds == "global":
        return None
    keys = ("lat_min", "lat_max", "lon_min", "lon_max")
    values = [float(part) for part in bounds.split(",")]
    if len(values) != len(keys):
        raise SystemExit(f"--bounds needs global or {','.join(keys)}; got {bounds!r}")
    return dict(zip(keys, values, strict=True))


@app.local_entrypoint()
def smoke_season_forecast(
    model: str = "fuxi",
    bounds: str = _SMOKE_BOUNDS,
    max_issue_dates: int = 2,
    lead_days: int = 2,
    init_source: str = "gfs",
    init_days: str = "0,3",
    season_start: str = "05-01",
    gcs_bucket: str = "",
    reset: bool = False,
) -> None:
    """Run one model's season through the store sweep, GPU rollouts, CPU
    assembly, and map building with this checkout's code (an ephemeral app, no
    deploy needed).

    Without --gcs-bucket the trajectories go to the Volume store, so the shared
    GCS store is untouched. Run it twice: the second run should report every
    issue date as stored and start no GPU container. --reset clears
    the Volume store for this model first, to exercise the cold path again;
    it cannot clear the GCS store, so it is refused with --gcs-bucket.

    --lead-days keeps rollouts short (2 days is 8 steps for a 6-hourly model).
    Short rollouts are stored under their own `lead{N}d` key, so they are never
    served as full-length trajectories; --lead-days 45 runs the real horizon.
    --bounds global plans the model's whole grid, as a Global raw forecast does.

        modal run --env staging modal/forecasts_app.py::smoke_season_forecast \\
            --model fuxi --max-issue-dates 2 --lead-days 2 --reset
    """
    if reset and gcs_bucket:
        raise SystemExit("--reset clears only the Volume store; drop --gcs-bucket for a cold run")
    archive_metadata = {"init_days": init_days, "spatial_bounds": _parse_bounds(bounds)}
    plan = plan_smoke_season.remote(
        model, archive_metadata, season_start, init_source, max_issue_dates, lead_days
    )
    print(f"==> Planned issue dates: {plan['runs'][0]['issue_dates']}")
    if reset:
        print(f"==> Clearing the Volume store for {model}/{init_source}")
        reset_volume_store.remote(model, init_source)

    config = {"season_plan": plan, "gcs_cache_bucket": gcs_bucket}
    t0 = time.perf_counter()
    rollout_failures = roll_out_missing_dates.remote(config)
    print(f"==> Rollouts done in {time.perf_counter() - t0:.0f}s")
    if rollout_failures:
        raise SystemExit(f"Rollouts failed: {rollout_failures}")
    report = publish_smoke_season.remote(f"smoke-{int(time.time())}", model, config)
    print(f"==> Season and map store built in {time.perf_counter() - t0:.0f}s")
    for key, value in report.items():
        print(f"    {key}: {value}")
