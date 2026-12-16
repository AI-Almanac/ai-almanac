"""Batch container entrypoint. The only control-plane input is a private S3 manifest."""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from uuid import UUID

import botocore.session
from botocore.config import Config

from ai_almanac.envs import blend_entrypoint
from ai_almanac.envs.manager import FORECAST_ENVIRONMENTS, run_forecast
from ai_almanac.server.services import forecast_pipeline, job_workload
from ai_almanac.server.services.aws_identity import worker_storage_client
from ai_almanac.server.services.aws_manifest import (
    PUBLICATION_MARKER,
    Manifest,
    check_inputs,
    load_manifest,
    trajectory_store,
)
from ai_almanac.server.services.aws_mirror import MirrorReader
from ai_almanac.server.services.cloud_inputs import PreferredDownload
from ai_almanac.server.services.storage import get_storage
from ai_almanac.settings import settings


class RunLog:
    """CloudWatch gets the full stream. Keep a bounded live tail in the platform."""

    def __init__(self, blob):
        self.blob = blob
        self.stream = sys.stdout
        self.tail = ""
        self.next_update = 0.0

    def write(self, text: str) -> int:
        self.stream.write(text)
        self.tail = (self.tail + text)[-256_000:]
        if time.monotonic() >= self.next_update:
            self.publish()
        return len(text)

    def flush(self):
        self.stream.flush()

    def publish(self):
        self.next_update = time.monotonic() + 30
        try:
            self.blob.upload_from_string(self.tail, content_type="text/plain")
        except Exception:  # The original failure or result must survive a log outage.
            self.stream.write("Could not update the run log.\n")


@contextmanager
def _logging(bucket, job_id: str, rollout: bool):
    index = os.environ.get("AWS_BATCH_JOB_ARRAY_INDEX", "0")
    name = f"work/rollout-{index}.log" if rollout else "run.log"
    log = RunLog(bucket.blob(f"{job_id}/{name}"))
    with redirect_stdout(log), redirect_stderr(log):
        try:
            yield
        except Exception:
            traceback.print_exc()
            if rollout:
                # The dependent CPU task will never start on a GPU failure.
                log.blob = bucket.blob(f"{job_id}/run.log")
            raise
        finally:
            log.publish()


def _download_blend(config: dict, bucket, workspace: Path) -> dict:
    blend = config["blend_config_snapshot"]
    folder = workspace / "trained-blend"
    folder.mkdir()
    workflow = blend_entrypoint._load_workflow()
    for filename in (workflow.FINAL_COEF_FILENAME, workflow.FOREST_MODEL_FILENAME):
        blob = bucket.blob(f"{config['blend_id']}/output/{filename}")
        if blob.exists():
            blob.download_to_filename(str(folder / filename))
    if (folder / workflow.FINAL_COEF_FILENAME).exists() and workflow._first_trained_forecast_year(
        blend
    ) is not None:
        # The same fast path as score_live_season. Historical archives can span decades.
        blend = {**blend, "model_files": {}}
    return {**config, "blend_config_snapshot": {**blend, "blend_output_uri": str(folder)}}


def _compute(
    job_id: str, config: dict, bucket, workspace: Path, prefer: PreferredDownload | None
) -> None:
    kind = config.get("job_type", "benchmark")
    if kind == "forecast":
        if forecast_pipeline.scores_against_blend(config):
            config = _download_blend(config, bucket, workspace)
        job_workload._run_forecast(
            job_id, config, trajectory_store=trajectory_store(config), prefer=prefer
        )
    elif kind == "blend":
        job_workload._run_blend(job_id, config, prefer=prefer)
    else:
        dataset = config.get("dataset_config") or {}
        if dataset.get("provider") == "era5_arco":
            from ai_almanac_tools.benchmark_observations import fetch_remote_obs

            obs = workspace / "observations"
            obs.mkdir()
            fetch_remote_obs(dataset, config["romp_params"], obs)
            config = {**config, "obs_dir": str(obs)}
        job_workload._run_pixi(job_id, config, prefer=prefer)


def _publish(bucket, job_id: str, workspace: Path, config: dict) -> None:
    def upload(path: Path):
        if path.is_symlink() or not path.resolve().is_relative_to(workspace):
            raise ValueError("Output outside job workspace")
        name = path.relative_to(workspace).as_posix()
        bucket.blob(f"{job_id}/{name}").upload_from_filename(str(path))

    def files(kind: str):
        return [path for path in (workspace / kind).rglob("*") if path.is_file()]

    outputs = files("output")
    if not outputs:
        raise RuntimeError("The workload produced no results")
    derived = files("derived")
    # A map root advertises the existence of all of its chunks.
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(upload, outputs + files("figure")))
        list(pool.map(upload, [p for p in derived if p.name != "zarr.json"]))
        for path in sorted(
            (p for p in derived if p.name == "zarr.json"), key=lambda p: -len(p.parts)
        ):
            upload(path)
    if config.get("train_day_level_blend"):
        forest = blend_entrypoint._load_workflow().FOREST_MODEL_FILENAME
        status = "complete" if (workspace / "output" / forest).is_file() else "failed"
        bucket.blob(f"{job_id}/work/day-level-status").upload_from_string(status)


def _rollout(manifest: Manifest, workspace: Path) -> None:
    index = int(os.environ.get("AWS_BATCH_JOB_ARRAY_INDEX", "0"))
    if not 0 <= index < len(manifest.rollouts):
        raise ValueError("Unexpected forecast task index")
    work = manifest.rollouts[index]
    plan = forecast_pipeline.SeasonPlan.parse(manifest.config["season_plan"])
    run = plan.run(work.member)
    if run.model.env not in FORECAST_ENVIRONMENTS:
        raise ValueError("Unsupported forecast model environment")
    request = workspace / "rollout.json"
    request.write_text(work.model_dump_json())
    plan_file = workspace / "plan.json"
    plan_file.write_text(json.dumps(plan.to_dict()))
    process = run_forecast(
        [
            "python",
            "-m",
            "ai_almanac.envs.aws_rollout",
            str(plan_file),
            str(request),
            trajectory_store(manifest.config),
        ],
        env=os.environ.copy(),
        environment=run.model.env,
    )
    job_workload._stream_process(process)


def run(phase: str, job_id: str, digest: str, s3, client) -> None:
    if settings.storage_backend != "local" or settings.deployment_mode != "shared":
        raise RuntimeError("Workers require isolated disk and public-only S3 sources")
    job_id = str(UUID(job_id))
    bucket = client.bucket(settings.gcs_outputs_bucket)
    with _logging(bucket, job_id, phase == "rollout"):
        manifest = load_manifest(s3, os.environ["ALMANAC_REQUEST_BUCKET"], job_id, digest)
        check_inputs(manifest.config, settings.gcs_outputs_bucket, settings.gcs_data_bucket)
        workspace = get_storage().job_dir(job_id)
        workspace.mkdir(parents=True, exist_ok=True)
        forecast_pipeline.use_gcs_client(client)
        if phase == "rollout":
            _rollout(manifest, workspace)
        elif phase == manifest.config.get("job_type", "benchmark"):
            mirror = None
            if target := os.environ.get("ALMANAC_MIRROR_BUCKET"):
                mirror = MirrorReader(client.bucket(settings.gcs_data_bucket), s3, target)
            try:
                _compute(
                    job_id, manifest.config, bucket, workspace, mirror.download if mirror else None
                )
            finally:
                if mirror:
                    print(json.dumps({"mirror_reads": mirror.counts}), flush=True)
            _publish(bucket, job_id, workspace, manifest.config)
            # Batch eventually removes terminal jobs. Record success only after all uploads.
            bucket.blob(f"{job_id}/{PUBLICATION_MARKER}").upload_from_string(job_id)
        else:
            raise ValueError("Job type does not match its definition")
        print("==> Work complete", flush=True)


if __name__ == "__main__":
    s3 = botocore.session.get_session().create_client(
        "s3",
        region_name=os.environ["AWS_REGION"],
        config=Config(connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 2}),
    )
    run(*sys.argv[1:], s3, worker_storage_client())
