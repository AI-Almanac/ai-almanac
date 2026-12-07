"""Run the live-forecast workflow inside its managed Pixi environments.

Split into two phases because the model rollouts and the blend scoring run in
different environments:

  - ``inference``: roll a subset of models across the season-to-date and stage
    each model's season NetCDF. Runs in a forecast model-group environment
    (see envs.manager.FORECAST_ENVIRONMENTS) — the AIFS families pin
    incompatible deps, so a job's models are grouped by `env` and this phase is
    invoked once per group.
  - ``score``: assemble the staged season files and score against the trained
    blend. Runs in the *blending* environment — scoring only needs blending's
    stack (numpy/pandas/sklearn), which conflicts with earth2studio's pins, so
    it must not live in a forecast env. A forecast without a blend skips this
    phase; the server publishes its staged seasons directly.

forecast_pipeline is a plain module with no Modal dependency, imported normally
here. The scoring step reuses blend_entrypoint's Modal-stubbing loader for
blending_app.py's pure score_live_forecast function only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import traceback
from pathlib import Path

from ai_almanac.envs.blend_entrypoint import _forecast_files, _load_workflow, _netcdf_files
from ai_almanac.paths import cache_dir
from ai_almanac.server.services import forecast_pipeline
from ai_almanac.server.services.forecast_pipeline import (
    SeasonPlan,
    refuse_init_sources_the_registry_rules_out,
)
from ai_almanac.settings import get_packaged_forecast_models


def _run_season_bundle(plan: SeasonPlan, member: str) -> Path:
    """Season-scoring deliverable: roll this member's model across its planned
    issue dates and write one NetCDF matching the historical `{year}.nc` schema."""
    scratch_root = Path(tempfile.mkdtemp(prefix=f"season-scratch-{member}-"))
    stage_root = Path(tempfile.mkdtemp(prefix=f"season-{member}-"))
    out_path = stage_root / f"{plan.season}.nc"
    return forecast_pipeline.generate_season_forecast_netcdf(
        plan,
        member,
        scratch_root,
        out_path,
        store=cache_dir() / "season-forecasts",
    )


def _local_blend_artifact(blend_output_uri: str, filename: str) -> bytes | None:
    """A trained blend's output file when the blend ran locally; cloud blends
    (gs://) are scored on Modal, not here."""
    if not blend_output_uri or blend_output_uri.startswith("gs://"):
        return None
    path = Path(blend_output_uri) / filename
    return path.read_bytes() if path.is_file() else None


def _score_live(
    config: dict, live_year: int, live_forecast_paths: dict[str, Path], output_dir: Path
) -> None:
    """Score the staged live season files against the trained blend through
    blending_app.py's score_live_season, the same path the Modal runner takes,
    reading inputs from local files instead of GCS."""
    workflow = _load_workflow()
    blend_config = config["blend_config_snapshot"]
    blend_output_uri = str(blend_config.get("blend_output_uri") or "")

    print(f"==> Scoring live season {live_year} against trained blend", flush=True)
    scores = workflow.score_live_season(
        blend_config,
        {name: workflow._bundle_files([path]) for name, path in live_forecast_paths.items()},
        live_year,
        obs_bundle=workflow._bundle_files(_netcdf_files(blend_config["obs_dir"])),
        load_historical=lambda name: workflow._bundle_files(_forecast_files(blend_config, name)),
        read_artifact=lambda filename: _local_blend_artifact(blend_output_uri, filename),
        cache_dir=str(cache_dir() / "blend-intermediates"),
        resources=workflow.LOCAL_INTERMEDIATE_RESOURCES,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    workflow._write_live_scores(scores, output_dir)


def _release_gpu_memory() -> None:
    """Hand the previous model's cached CUDA blocks back before the next loads,
    so the caching allocator doesn't hold two models' worth of memory."""
    import gc

    import torch

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def run_inference(plan: SeasonPlan, members: list[str], staging_dir: Path) -> None:
    """Roll each requested member across its planned issue dates (serving stored
    dates and rolling out only misses) and stage its season file as
    `<staging_dir>/<member>.nc` for the later scoring phase."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    failures: dict[str, str] = {}

    print(f"==> Season inference for {members}", flush=True)
    for member in members:
        try:
            season_path = _run_season_bundle(plan, member)
            shutil.copy(season_path, staging_dir / f"{member}.nc")
        except Exception as exc:  # noqa: BLE001
            failures[f"{member} (season)"] = str(exc)
            traceback.print_exc()
        _release_gpu_memory()

    if failures:
        raise RuntimeError(f"Forecast inference failed for {sorted(failures)}: {failures}")


def run_scoring(config: dict, plan: SeasonPlan, staging_dir: Path, output_dir: Path) -> None:
    """Score the assembled season (all staged model files) against the trained
    blend. The raw short-lead map deliverable was dropped (D1): it re-ran a
    rollout already contained in the season loop's latest issue date."""
    blend_config = config.get("blend_config_snapshot")
    if not blend_config:
        raise RuntimeError("Forecast job config is missing its blend snapshot")

    live_forecast_paths = {run.member: staging_dir / f"{run.member}.nc" for run in plan.runs}
    missing = [m for m, p in live_forecast_paths.items() if not p.is_file()]
    if missing:
        raise RuntimeError(f"Cannot score; missing staged season data for {missing}")

    _score_live(config, plan.season, live_forecast_paths, output_dir)
    forecast_pipeline.publish_season_files(list(live_forecast_paths), staging_dir, output_dir)
    print("==> Forecast generation complete", flush=True)


def _season_plan(config: dict) -> SeasonPlan:
    """The job's season plan, held to the packaged registry's init sources: a
    plan queued before models listed them parses as allowing any source."""
    plan = SeasonPlan.parse(config.get("season_plan"))
    refuse_init_sources_the_registry_rules_out(plan, get_packaged_forecast_models())
    return plan


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["inference", "score"], required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--staging-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--models", help="Comma-separated model ids for the inference phase.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    plan = _season_plan(config)

    if args.phase == "inference":
        members = [m for m in (args.models or "").split(",") if m]
        run_inference(plan, members, args.staging_dir)
    else:
        if not args.output_dir:
            parser.error("--output-dir is required for the score phase")
        run_scoring(config, plan, args.staging_dir, args.output_dir)


if __name__ == "__main__":
    main()
