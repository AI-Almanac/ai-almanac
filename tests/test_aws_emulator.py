"""Actual AWS Emulator API calls. Run with scripts/test-aws-emulator.sh."""

from __future__ import annotations

import json
import os
from datetime import date
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import botocore.session
import pytest
import sqlalchemy as sa
import xarray as xr
from botocore.config import Config

from ai_almanac.server.db import get_db
from ai_almanac.server.services import (
    aws_mirror,
    aws_runner,
    aws_worker,
    cloud_inputs,
    forecast_pipeline,
    job_manager,
    job_submission,
)
from ai_almanac.server.services.aws_identity import Clients
from ai_almanac.server.services.aws_manifest import Manifest, load_manifest, manifest_key
from ai_almanac.server.services.execution import RunnerHandle
from ai_almanac.server.services.ledger import Attribution
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.tables import jobs
from ai_almanac.settings import settings
from tests.helpers.forecasts import live_model_archive
from tests.helpers.mirror import Source
from tests.helpers.records import seed_source
from tests.range_read_fs import cloud_objects_over

pytestmark = pytest.mark.skipif(
    os.getenv("ALMANAC_AWS_EMULATOR") != "1", reason="requires AWS Emulator"
)


@pytest.fixture(scope="module")
def emulator():
    endpoint = "https://127.0.0.1:19297"
    assert os.environ["AWS_ENDPOINT_URL"] == endpoint
    sdk = botocore.session.get_session()
    assert sdk.get_credentials().access_key.startswith("EMULATOR")

    def client(name):
        return sdk.create_client(
            name,
            endpoint_url=endpoint,
            verify=os.environ["AWS_CA_BUNDLE"],
            region_name="us-east-1",
            config=Config(inject_host_prefix=False, s3={"addressing_style": "path"}),
        )

    assert client("sts").get_caller_identity()["Account"] == "000000000000"
    batch, s3 = client("batch"), client("s3")
    prefix = "almanac-" + uuid4().hex[:10]
    s3.create_bucket(Bucket=prefix)
    env = batch.create_compute_environment(
        computeEnvironmentName=prefix,
        type="UNMANAGED",
        serviceRole="arn:aws:iam::000000000000:role/AWSBatchServiceRole",
    )
    routes = {}
    for pool in ("cpu", "gpu"):
        routes[pool + "_queue"] = batch.create_job_queue(
            jobQueueName=f"{prefix}-{pool}",
            priority=1,
            computeEnvironmentOrder=[
                {"order": 1, "computeEnvironment": env["computeEnvironmentArn"]}
            ],
        )["jobQueueArn"]
    for name in ("benchmark", "blend", "forecast", "rollout"):
        requirements = [{"type": "MEMORY", "value": "65536"}, {"type": "VCPU", "value": "8"}]
        if name == "rollout":
            requirements.append({"type": "GPU", "value": "1"})
        routes[name] = batch.register_job_definition(
            jobDefinitionName=f"{prefix}-{name}",
            type="container",
            containerProperties={
                "image": "example.invalid/almanac",
                "command": [name, "Ref::job_id", "Ref::digest"],
                "resourceRequirements": requirements,
            },
        )["jobDefinitionArn"]
    config = aws_runner.BatchConfig(region="us-east-1", role_arn="unused", bucket=prefix, **routes)
    return config, Clients(batch, s3)


@pytest.fixture
def remote(emulator, monkeypatch):
    config, clients = emulator
    settings.job_runner = "aws_batch"
    settings.storage_backend = "gcs"
    settings.gcs_outputs_bucket = "outputs"
    settings.gcs_data_bucket = "data"
    settings.aws_batch_config = config.model_dump_json()
    runner = aws_runner.get_batch_runner()
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    # The API needs no workspace, and no test may consult a real Google project.
    monkeypatch.setattr(
        job_submission, "get_storage", lambda: type("Remote", (), {"is_local": False})()
    )
    return runner


async def submitted(job_id, runner, kind):
    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == job_id))).mappings().one()
    assert row["runner"] == "aws_batch" and row["status"] == "queued"
    handle = RunnerHandle.from_dict(row["runner_handle"])
    clients = runner.identity.clients()
    job = clients.batch.describe_jobs(jobs=[handle.external_id])["jobs"][0]
    assert job["jobDefinition"] == getattr(runner.config, kind)
    assert job["jobQueue"] == runner.config.cpu_queue
    assert set(job["parameters"]) == {"job_id", "digest"}
    manifest = load_manifest(clients.s3, runner.config.bucket, job_id, job["parameters"]["digest"])
    assert manifest.config.get("job_type", "benchmark") == kind
    assert runner.recover(job_id) == handle
    assert (await runner.inspect(handle)).status == "queued"
    return handle, manifest, job


async def cancel(job_id, runner, handle):
    # Changing the default must not strand an already-submitted job.
    settings.job_runner = "modal"
    await job_manager.signal_cancel(job_id)
    await job_manager.reconcile_jobs()
    async with get_db() as conn:
        assert (
            await conn.execute(sa.select(jobs.c.status).where(jobs.c.id == job_id))
        ).scalar_one() == "canceled"
    assert (await runner.inspect(handle)).status == "failed"


async def test_benchmark_api_to_private_manifest_and_back(remote, client, as_new_user):
    obs = await seed_source("obs", "Rain", "gs://data/obs", (1998, 2024))
    model = await seed_source("model", "AIFS", "s3://public-data/aifs", (1998, 2024))
    result = await client.post(
        "/jobs", headers=as_new_user, json={"dataset_id": obs, "model_name": model}
    )
    assert result.is_success, result.text
    job_id = result.json()["id"]
    handle, manifest, _ = await submitted(job_id, remote, "benchmark")
    assert manifest.config["model_dir"] == "s3://public-data/aifs"
    s3 = remote.identity.clients().s3
    request = {"Bucket": remote.config.bucket, "Key": manifest_key(job_id)}
    assert not s3.get_object_tagging(**request)["TagSet"]
    await cancel(job_id, remote, handle)
    assert s3.get_object_tagging(**request)["TagSet"] == [{"Key": "retired", "Value": "true"}]


async def test_blend_with_cloud_files(remote, user_id):
    obs = await seed_source("obs", "Rain", "gs://data/obs")
    model = await seed_source("model", "AIFS", "s3://public-data/aifs")
    blend = await job_submission.create_blend_for_user(
        job_submission.BlendCreate(
            name="Trial",
            obs_dataset_id=obs,
            model_ids=[model],
            params=job_submission.BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    handle, manifest, _ = await submitted(blend.id, remote, "blend")
    assert len(manifest.config["model_files"]["aifs"]) == 6
    await cancel(blend.id, remote, handle)


@pytest.mark.parametrize("missing", [0, 1, 6])
async def test_forecast_rollouts_and_cpu_dependency(remote, user_id, monkeypatch, missing):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 11, 5))
    monkeypatch.setattr(
        forecast_pipeline, "unstored_issue_dates", lambda store, key, dates: dates[:missing]
    )
    forecast = await job_submission.create_forecast_for_user(
        job_submission.ForecastCreate(
            models=[await live_model_archive()],
            params=job_submission.ForecastParams(extent="global"),
            season_year=2026,
            season=SeasonWindow(name="Kiremt", last_issue_date="07-15"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    handle, manifest, job = await submitted(forecast.id, remote, "forecast")
    assert sum(len(chunk.issue_dates) for chunk in manifest.rollouts) == missing
    batch = remote.identity.clients().batch
    if missing:
        rollout_id = handle.metadata["rollout_id"]
        assert job["dependsOn"][0]["jobId"] == rollout_id
        gpu = batch.describe_jobs(jobs=[rollout_id])["jobs"][0]
        assert gpu["jobQueue"] == remote.config.gpu_queue
        assert gpu["jobDefinition"] == remote.config.rollout
        assert gpu.get("arrayProperties", {}).get("size", 1) == len(manifest.rollouts)
    else:
        assert not handle.metadata and not job["dependsOn"]
    await cancel(forecast.id, remote, handle)
    if missing:
        assert batch.describe_jobs(jobs=[rollout_id])["jobs"][0]["status"] == "FAILED"


@pytest.fixture
def mirror(emulator):
    _, clients = emulator
    bucket = "mirror-" + uuid4().hex[:10]
    clients.s3.create_bucket(Bucket=bucket)
    return Source(), clients.s3, bucket


def test_selective_sync_and_incremental_refresh(mirror, tmp_path):
    source, s3, bucket = mirror
    included = {"models/example/a.nc", "obs/example/b.nc", "season-forecasts/v1/c.nc"}
    for key in included | {
        "models-other/x",
        "blend-intermediates/y",
        "latest-forecasts/z",
        "boundaries/b",
    }:
        source.put(key, b"old")
    s3.put_object(Bucket=bucket, Key="unrelated", Body=b"keep")
    assert aws_mirror.sync(*mirror) == {"copied": 3, "copied_bytes": 9}
    assert {o["Key"] for o in s3.list_objects_v2(Bucket=bucket)["Contents"]} == included | {
        "unrelated"
    }
    assert aws_mirror.sync(*mirror) == {"unchanged": 3}
    reader = aws_mirror.MirrorReader(*mirror)
    for key in included:
        assert reader.download("gs://data/" + key, tmp_path / key)
        assert (tmp_path / key).read_bytes() == b"old"
    assert not source.downloads

    source.put("obs/example/b.nc", b"new")
    source.put("obs/d.nc", b"added")
    del source.objects["models/example/a.nc"]
    for key in ("obs/example/b.nc", "obs/d.nc"):
        assert reader.download("gs://data/" + key, tmp_path / key)
        assert (tmp_path / key).read_bytes() == source.objects[key].data
    assert source.downloads == ["obs/example/b.nc", "obs/d.nc"]
    assert aws_mirror.sync(*mirror) == {
        "copied": 2,
        "copied_bytes": 8,
        "unchanged": 1,
        "removed": 1,
    }
    assert {o["Key"] for o in s3.list_objects_v2(Bucket=bucket)["Contents"]} == {
        "unrelated",
        "obs/example/b.nc",
        "obs/d.nc",
        "season-forecasts/v1/c.nc",
    }
    source.downloads.clear()
    assert reader.download("gs://data/obs/example/b.nc", tmp_path / "updated")
    assert (tmp_path / "updated").read_bytes() == b"new"
    assert not source.downloads


def test_large_archive_survives_multipart_sync(mirror, tmp_path, monkeypatch):
    source, _, _ = mirror
    monkeypatch.setattr(aws_mirror, "_PART_BYTES", 5 * 1024**2)
    payload = b"data" * (2 * 1024**2)
    source.put("models/large.nc", payload)
    aws_mirror.sync(*mirror)
    assert aws_mirror.MirrorReader(*mirror).download(
        "gs://data/models/large.nc", tmp_path / "large"
    )
    assert not source.downloads and (tmp_path / "large").read_bytes() == payload
    assert aws_mirror.sync(*mirror) == {"unchanged": 1}


def test_daily_sync_repairs_same_length_corruption(mirror, tmp_path):
    source, s3, bucket = mirror
    key = "models/weather.nc"
    source.put(key, b"good")
    aws_mirror.sync(*mirror)
    metadata = s3.head_object(Bucket=bucket, Key=key)["Metadata"]
    s3.put_object(Bucket=bucket, Key=key, Metadata=metadata, Body=b"evil")
    reader = aws_mirror.MirrorReader(*mirror)
    assert reader.download("gs://data/" + key, tmp_path / "first")
    assert source.downloads == [key] and (tmp_path / "first").read_bytes() == b"good"
    assert aws_mirror.sync(*mirror)["copied"] == 1
    assert reader.download("gs://data/" + key, tmp_path / "second")
    assert source.downloads == [key] and (tmp_path / "second").read_bytes() == b"good"


FIXTURES = Path(__file__).parents[1] / "testdata" / "ethiopia"


@pytest.fixture
def run_worker(emulator, mirror, monkeypatch):
    routes, _ = emulator
    source, s3, bucket = mirror
    settings.deployment_mode = "shared"
    settings.storage_backend = "local"
    settings.gcs_data_bucket, settings.gcs_outputs_bucket = "data", "outputs"
    monkeypatch.setenv("ALMANAC_MIRROR_BUCKET", bucket)
    monkeypatch.setenv("ALMANAC_REQUEST_BUCKET", routes.bucket)
    monkeypatch.setattr(forecast_pipeline, "_gcs_client_singleton", None)
    outputs = Mock()
    client = Mock()
    client.bucket.side_effect = {"data": source, "outputs": outputs}.__getitem__

    def execute(config):
        job = str(uuid4())
        manifest = (
            Manifest(version=1, job_id=job, rollouts=[], config=config).model_dump_json().encode()
        )
        s3.put_object(Bucket=routes.bucket, Key=manifest_key(job), Body=manifest)
        aws_worker.run(config["job_type"], job, sha256(manifest).hexdigest(), s3, client)
        outputs.blob.return_value.upload_from_string.assert_any_call(job)
        return aws_worker.get_storage().job_dir(job), outputs

    return execute


@pytest.mark.parametrize("kind", ["benchmark", "blend"])
def test_job_archive_and_observation_staging(mirror, tmp_path, monkeypatch, kind, run_worker):
    from ai_almanac.server.services import job_workload

    source, _, _ = mirror
    files = cloud_objects_over(FIXTURES / "obs", "gs://data/obs")
    files.objects |= cloud_objects_over(FIXTURES / "fuxi", "gs://data/models/fuxi").objects
    for key, path in files.objects.items():
        source.put(key.removeprefix("data/"), path.read_bytes())
    aws_mirror.sync(*mirror)
    source.put("obs/2000.nc", b"new observations")
    monkeypatch.setattr(cloud_inputs, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(cloud_inputs.object_store, "filesystem", lambda scheme: files)
    # Stop at the scientific process boundary. The worker must pass verified local paths.
    monkeypatch.setattr(aws_worker, "_publish", Mock())
    process = Mock(stdout=[])
    process.wait.return_value = 0
    config = {"job_type": kind, "obs_dir": "gs://data/obs", "model_name": "fuxi"}
    if kind == "benchmark":
        config["model_dir"] = "gs://data/models/fuxi"
        config["romp_params"] = {"start_date": "1999-05-01", "end_date": "1999-07-31"}
        writer = Mock(return_value=tmp_path / "config")
        monkeypatch.setattr(job_workload, "write_romp_config", writer)
        monkeypatch.setattr(job_workload, "build_job_env", lambda *args: {})
        monkeypatch.setattr(job_workload, "pixi_run", Mock(return_value=process))
        run_worker(config)
        staged = writer.call_args.args[1]
        model = Path(staged["model_dir"]) / "1999.nc"
    else:
        config["model_names"] = ["fuxi"]
        config["model_files"] = {"fuxi": ["gs://data/models/fuxi/1999.nc"]}
        monkeypatch.setattr(job_workload, "blending_pixi_run", Mock(return_value=process))
        root, _ = run_worker(config)
        staged = json.loads((root / "blend-config.json").read_text())
        model = Path(staged["model_files"]["fuxi"][0])
    assert model.read_bytes() == (FIXTURES / "fuxi/1999.nc").read_bytes()
    assert (Path(staged["obs_dir"]) / "2000.nc").read_bytes() == b"new observations"
    assert source.downloads == ["obs/2000.nc"]
    assert not files.downloads


def test_forecast_worker_assembles_mixed_s3_and_new_gcs_trajectories(run_worker, mirror, tmp_path):
    source, _, _ = mirror
    model = forecast_pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
    plan = forecast_pipeline.plan_season(
        {"fuxi": (model, forecast_pipeline.ArchiveLayout.parse({}))},
        season=1998,
        season_start_month_day="05-02",
        today=date(1998, 5, 20),
        init_source="gfs",
        max_issue_dates=2,
        extent=forecast_pipeline.GlobalGrid(),
    )
    run = plan.runs[0]
    key = plan.key(run)
    with xr.open_dataset(FIXTURES / "fuxi/1998.nc") as ds:
        for index, issue in enumerate(run.issue_dates):
            forecast_pipeline.write_stored_trajectory(
                tmp_path, key, issue, ds.tp.isel(time=index, drop=True)
            )
            last = key.uri("season-forecasts", issue)
            source.put(last, Path(key.uri(tmp_path, issue)).read_bytes())
            if index == 0:
                aws_mirror.sync(*mirror)

    root, outputs = run_worker(
        {"job_type": "forecast", "gcs_cache_bucket": "data", "season_plan": plan.to_dict()}
    )
    result = root / "output" / forecast_pipeline.season_output_name("fuxi")
    with xr.open_dataset(result) as ds:
        assert ds.sizes["time"] == 2
    assert source.downloads == [last]
    outputs.blob.return_value.upload_from_filename.assert_any_call(str(result))
