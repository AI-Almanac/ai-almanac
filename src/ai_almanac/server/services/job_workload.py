"""Execute a job's computational workload without owning lifecycle state."""

from __future__ import annotations

import json
import os
import subprocess
from functools import partial
from pathlib import Path

import ai_almanac_tools
import sqlalchemy as sa

from ai_almanac.envs.manager import run as pixi_run
from ai_almanac.envs.manager import run_blending as blending_pixi_run
from ai_almanac.envs.manager import run_forecast as forecast_pixi_run
from ai_almanac.paths import blending_env_dir, cache_dir
from ai_almanac.server.services import stub_outputs
from ai_almanac.server.services.bundle import build_job_env
from ai_almanac.server.services.cloud_inputs import (
    PreferredDownload,
    with_local_blend_copies,
    with_local_copies,
)
from ai_almanac.server.services.focus_area import materialize_focus_mask
from ai_almanac.server.services.romp import write_romp_config
from ai_almanac.server.services.storage import get_storage
from ai_almanac.server.sync_db import sync_engine
from ai_almanac.server.tables import jobs
from ai_almanac.settings import settings


def run_job_workload(job_id: str) -> None:
    with sync_engine().connect() as conn:
        row = conn.execute(sa.select(jobs.c.config_json).where(jobs.c.id == job_id)).fetchone()
    if not row:
        raise RuntimeError(f"job not found: {job_id}")
    config = json.loads(row[0] or "{}")
    if config.get("job_type") == "blend":
        _run_blend(job_id, config)
    elif config.get("job_type") == "forecast":
        _run_forecast(job_id, config)
    elif settings.runner_mode == "pixi":
        _run_pixi(job_id, config)
    else:
        _run_stub(job_id, config)


def _run_pixi(job_id: str, config: dict, *, prefer: PreferredDownload | None = None) -> None:
    storage = get_storage()
    output_dir_raw, figure_dir_raw = storage.job_output_uri(job_id)
    output_dir = Path(output_dir_raw)
    figure_dir = Path(figure_dir_raw)
    config = materialize_focus_mask(with_local_copies(config, prefer=prefer), output_dir.parent)
    config_path = write_romp_config(job_id, config, output_dir, figure_dir)
    env = build_job_env(config, output_dir_raw, figure_dir_raw)
    process_env = os.environ.copy()
    process_env.update(env)

    print(f"==> Benchmark config: {config_path}", flush=True)
    print("==> Starting onset scoring...", flush=True)
    process = pixi_run(["momp-run", "-p", str(config_path)], env=process_env)
    _stream_process(process)

    if config.get("compute_e2s_metrics"):
        print("==> Starting rainfall verification metrics...", flush=True)
        metrics_script = Path(__file__).with_name("extended_metrics.py")
        metrics_process = pixi_run(["python", str(metrics_script)], env=process_env)
        try:
            _stream_process(metrics_process)
        except subprocess.CalledProcessError as exc:
            print(
                f"WARNING: Rainfall verification metrics exited with code {exc.returncode}; "
                "Onset scores are still available.",
                flush=True,
            )


def _run_blend(job_id: str, config: dict, *, prefer: PreferredDownload | None = None) -> None:
    storage = get_storage()
    if not storage.is_local:
        raise RuntimeError("Local blend execution requires local storage")
    output_dir_raw, _ = storage.job_output_uri(job_id)
    output_dir = Path(output_dir_raw)
    config_path = output_dir.parent / "blend-config.json"
    config = {
        **with_local_blend_copies(config, prefer=prefer),
        "cache_dir": str(cache_dir() / "blend-intermediates"),
    }
    config_path.write_text(json.dumps(config))
    entrypoint = Path(__file__).parents[2] / "envs" / "blend_entrypoint.py"
    process_env = os.environ.copy()
    process_env["ALMANAC_BLENDING_ROOT"] = str(blending_env_dir() / "onset-blending")

    print(f"==> Blend config: {config_path}", flush=True)
    print("==> Starting model blending...", flush=True)
    process = blending_pixi_run(
        [
            "python",
            str(entrypoint),
            "--config",
            str(config_path),
            "--output-dir",
            str(output_dir),
        ],
        env=process_env,
    )
    _stream_process(process)


def _group_forecast_models_by_env(config: dict) -> dict[str, list[str]]:
    """Group a job's blend members by execution environment, so each
    incompatible AIFS family is rolled out in its own subprocess (see
    FORECAST_ENVIRONMENTS). Members run the registry model their plan names."""
    from ai_almanac.server.services.forecast_pipeline import SeasonPlan

    groups: dict[str, list[str]] = {}
    for run in SeasonPlan.parse(config.get("season_plan")).runs:
        groups.setdefault(run.model.env, []).append(run.member)
    return groups


def _run_forecast(
    job_id: str,
    config: dict,
    *,
    trajectory_store: str | None = None,
    prefer: PreferredDownload | None = None,
) -> None:
    from ai_almanac.server.services import forecast_pipeline

    storage = get_storage()
    if not storage.is_local:
        raise RuntimeError("Local forecast execution requires local storage")
    output_dir_raw, _ = storage.job_output_uri(job_id)
    output_dir = Path(output_dir_raw)
    config_path = output_dir.parent / "forecast-config.json"
    if forecast_pipeline.scores_against_blend(config):
        config = {
            **config,
            "blend_config_snapshot": with_local_blend_copies(
                config["blend_config_snapshot"], prefer=prefer
            ),
        }
    config_path.write_text(json.dumps(config))
    staging_dir = output_dir.parent / "season-staging"
    entrypoint = Path(__file__).parents[2] / "envs" / "forecast_entrypoint.py"
    process_env = os.environ.copy()
    process_env["PYTHONPATH"] = os.pathsep.join(
        [*_forecast_package_roots(), *filter(None, [process_env.get("PYTHONPATH")])]
    )
    # Let the caching allocator return freed blocks instead of fragmenting;
    # on unified-memory hosts the chat model wakes into what is left over.
    # Matches the Modal inference images (modal/forecasts_app.py).
    process_env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

    print(f"==> Forecast config: {config_path}", flush=True)

    # Inference: one subprocess per model-group environment (the AIFS families
    # can't share an env). Each stages its models' season files into staging_dir.
    groups = _group_forecast_models_by_env(config)
    if trajectory_store:
        _assemble_stored_forecast(config, trajectory_store, staging_dir, prefer)
    else:
        _run_forecast_groups(groups, entrypoint, config_path, staging_dir, process_env)

    if forecast_pipeline.scores_against_blend(config):
        _score_in_blending_env(entrypoint, config_path, staging_dir, output_dir, process_env)
    else:
        print("==> No blend to score against; publishing each model's season", flush=True)
        forecast_pipeline.publish_season_files(
            [member for members in groups.values() for member in members], staging_dir, output_dir
        )
    _publish_season_maps(job_id, [m for members in groups.values() for m in members], output_dir)
    if trajectory_store is None:
        _record_local_coverage(config)


def _assemble_stored_forecast(
    config: dict, store: str, staging_dir: Path, prefer: PreferredDownload | None
) -> None:
    from ai_almanac.server.services import forecast_pipeline

    plan = forecast_pipeline.SeasonPlan.parse(config["season_plan"])
    staging_dir.mkdir(parents=True, exist_ok=True)
    for run in plan.runs:
        forecast_pipeline.assemble_season_netcdf(
            store,
            plan.key(run),
            run,
            staging_dir / "scratch" / run.member,
            staging_dir / f"{run.member}.nc",
            prefer=prefer,
        )


def _run_forecast_groups(groups, entrypoint, config_path, staging_dir, process_env) -> None:
    for env_name, model_ids in groups.items():
        print(f"==> Season inference [{env_name}]: {model_ids}", flush=True)
        process = forecast_pixi_run(
            [
                "python",
                str(entrypoint),
                "--phase",
                "inference",
                "--config",
                str(config_path),
                "--staging-dir",
                str(staging_dir),
                "--models",
                ",".join(model_ids),
            ],
            env=process_env,
            environment=env_name,
        )
        _stream_process(process)


def _record_local_coverage(config: dict) -> None:
    # The rollout populated the shared trajectory store; record coverage so
    # later runs score against it GPU-free. Bookkeeping only — never fail an
    # otherwise-successful forecast over it.
    try:
        _mark_trajectory_coverage(config)
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: failed to record trajectory coverage: {exc}", flush=True)


def _publish_season_maps(job_id: str, members: list[str], output_dir: Path) -> None:
    """Build each published season's rainfall map store beside the job's outputs,
    as the Modal containers do, so the server never builds a large one itself. The
    map is derived from the published season, so failing to build it never fails
    the job: the server builds (or declines) a store without a root on first read."""
    from ai_almanac_tools.maps.store import publish_season_store

    from ai_almanac.server.services import forecast_pipeline

    write = partial(get_storage().write_derived, job_id)
    for member in members:
        season = output_dir / forecast_pipeline.season_output_name(member)
        try:
            publish_season_store(season, member, write)
        except Exception as exc:  # noqa: BLE001
            print(f"WARNING: no map store for {member}: {exc}", flush=True)


def _forecast_package_roots() -> list[str]:
    """Where the forecast subprocess finds ai_almanac and ai_almanac_tools. The
    forecast envs install neither, and in a checkout the two live in different
    source trees, so both directories go on its path."""
    roots = [Path(__file__).parents[3], Path(ai_almanac_tools.__file__).parents[1]]
    return list(dict.fromkeys(str(root) for root in roots))


def _score_in_blending_env(
    entrypoint: Path, config_path: Path, staging_dir: Path, output_dir: Path, process_env: dict
) -> None:
    """Score the staged seasons against the trained blend and publish them. Runs
    once, in the blending env: it only needs blending's stack, which conflicts
    with earth2studio's pins and so can't live in a forecast env."""
    print("==> Scoring against trained blend...", flush=True)
    score_env = process_env.copy()
    score_env["ALMANAC_BLENDING_ROOT"] = str(blending_env_dir() / "onset-blending")
    process = blending_pixi_run(
        [
            "python",
            str(entrypoint),
            "--phase",
            "score",
            "--config",
            str(config_path),
            "--staging-dir",
            str(staging_dir),
            "--output-dir",
            str(output_dir),
        ],
        env=score_env,
    )
    _stream_process(process)


def _mark_trajectory_coverage(config: dict) -> None:
    """Record which season init dates are now cached for each model's
    `(model, init_source, season)` set, and mark the set complete.

    Runs in the server environment (sync DB) after the rollout subprocess, so
    the forecast pixi env never needs database access. The dates are the job's
    season plan, the same ones the rollout covered. Modal-runner jobs are marked
    by the completion reconciler (trajectory_sets.mark_coverage_from_config).
    """
    from datetime import UTC, datetime

    from ai_almanac.server.services.forecast_pipeline import SeasonPlan
    from ai_almanac.server.tables import forecast_runs

    plan = SeasonPlan.parse(config.get("season_plan"))
    init_source = plan.init_source
    season = str(plan.season)
    now = datetime.now(UTC).isoformat()
    covered_by_model = plan.covered_dates()

    with sync_engine().begin() as conn:
        for name, dates in covered_by_model.items():
            covered = set(dates)
            row = (
                conn.execute(
                    sa.select(forecast_runs.c.id, forecast_runs.c.covered_init_dates).where(
                        forecast_runs.c.model_name == name,
                        forecast_runs.c.init_source == init_source,
                        forecast_runs.c.season == season,
                    )
                )
                .mappings()
                .fetchone()
            )
            if row is None:
                continue
            existing = row["covered_init_dates"] or []
            if isinstance(existing, str):
                existing = json.loads(existing)
            covered |= {str(item) for item in existing}
            conn.execute(
                sa.update(forecast_runs)
                .where(forecast_runs.c.id == row["id"])
                .values(
                    covered_init_dates=sorted(covered),
                    status="complete",
                    completed_at=now,
                )
            )


def _stream_process(process: subprocess.Popen) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end="", flush=True)
    exit_code = process.wait()
    if exit_code:
        raise subprocess.CalledProcessError(exit_code, process.args)


def _run_stub(job_id: str, config: dict) -> None:
    import time

    storage = get_storage()
    output_dir_raw, figure_dir_raw = storage.job_output_uri(job_id)
    output_dir = Path(output_dir_raw)
    figure_dir = Path(figure_dir_raw)
    model_name = config.get("model_name", "model")
    lat, lon = stub_outputs.resolve_grid(config)
    romp_params = config.get("romp_params") or {}
    probabilistic = bool(romp_params.get("probabilistic"))
    start_clim = romp_params.get("start_year_clim") or 1998
    end_clim = romp_params.get("end_year_clim") or 2024

    print("==> [STUB RUNNER] producing synthetic ROMP-shaped outputs", flush=True)
    for window in stub_outputs.WINDOWS:
        time.sleep(0.4)
        model_nc = output_dir / f"spatial_metrics_{model_name}_{window}.nc"
        stub_outputs.write_metric_nc(model_nc, lat, lon, model_name, window, config=config)
        print(f"    wrote {model_nc.name}", flush=True)
        clim_nc = output_dir / f"spatial_metrics_climatology_{window}.nc"
        stub_outputs.write_metric_nc(clim_nc, lat, lon, "climatology", window, config=config)
        print(f"    wrote {clim_nc.name}", flush=True)
        if probabilistic:
            for path in stub_outputs.write_skill_score_csvs(output_dir, model_name, window):
                print(f"    wrote {path.name}", flush=True)
    clim_doy_path = stub_outputs.write_climatology_onset_nc(
        output_dir, lat, lon, years_label=f"{start_clim}-{end_clim}"
    )
    print(f"    wrote {clim_doy_path.name}", flush=True)
    if probabilistic:
        meta_path = stub_outputs.write_run_metadata(output_dir, model_name, config=config)
        print(f"    wrote {meta_path.name}", flush=True)
    for figure_name in ("portrait", "panel_heatmap_skill"):
        path = figure_dir / f"{figure_name}_{model_name}.png"
        stub_outputs.write_placeholder_figure(path, model_name, figure_name)
        print(f"    wrote figure {path.name}", flush=True)
    print("==> [STUB RUNNER] complete", flush=True)
