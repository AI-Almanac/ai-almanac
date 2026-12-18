"""The provider can fail independently of the application and the workload."""

from __future__ import annotations

import io
import json
from datetime import date
from hashlib import sha256
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
import sqlalchemy as sa
from botocore.exceptions import ClientError, ReadTimeoutError
from fastapi import HTTPException

from ai_almanac.envs import aws_rollout
from ai_almanac.server.db import get_db
from ai_almanac.server.services import (
    aws_manifest,
    aws_runner,
    aws_worker,
    cloud_inputs,
    job_manager,
    job_submission,
)
from ai_almanac.server.services import (
    forecast_pipeline as pipeline,
)
from ai_almanac.server.services.aws_identity import Clients
from ai_almanac.server.services.execution import ExecutionRequest, ExecutionSnapshot, RunnerHandle
from ai_almanac.server.tables import jobs
from ai_almanac.settings import settings
from tests.helpers.records import insert_job

BENCHMARK = {"obs_dir": "gs://example/obs", "model_dir": "s3://archive/model"}
BLEND = {
    "job_type": "blend",
    "obs_dir": "gs://example/obs",
    "model_names": ["fuxi"],
    "model_files": {"fuxi": ["s3://archive/fuxi/2024.nc"]},
}


def _plan():
    model = pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
    return pipeline.plan_season(
        {"fuxi": (model, pipeline.ArchiveLayout.parse({}))},
        season=2026,
        season_start_month_day="05-01",
        today=date(2026, 5, 21),
        init_source="gfs",
    )


def _runner():
    return aws_runner.BatchRunner(
        aws_runner.BatchConfig(
            region="us-east-1",
            role_arn="role",
            cpu_queue="cpu",
            gpu_queue="gpu",
            bucket="test",
            benchmark="benchmark:1",
            blend="blend:1",
            forecast="forecast:1",
            rollout="rollout:1",
        )
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"obs_dir": "/mnt/weather"},
        {"model_dir": "s3://model/../obs"},
        {"model_dir": "gs://outputs/other/output"},
        {"ref_model_dir": "/tmp/model"},
        {"romp_params": {"ref_model_dir": "/tmp/model"}},
        {"romp_params": {"nc_mask": "/tmp/file"}},
        {"romp_params": {"thresh_file": "file:///private"}},
        {"env": {"PATH": "/tmp"}},
        {"dataset_config": {"provider": "era5_arco", "arco_url": "http://localhost"}},
        {"job_type": "other"},
    ],
)
def test_invalid_remote_data_is_rejected_before_persistence(invalid):
    settings.job_runner = "aws_batch"
    settings.gcs_outputs_bucket = "outputs"
    with pytest.raises(HTTPException) as exc:
        job_submission._runner_for_config({**BENCHMARK, **invalid})
    assert exc.value.status_code == 422


def test_batch_does_not_fall_back_to_the_local_supervisor():
    settings.job_runner = "aws_batch"
    settings.storage_backend = "local"
    with pytest.raises(HTTPException) as exc:
        job_submission._runner_for_config(BENCHMARK)
    assert exc.value.status_code == 503


def test_snapshot_cannot_select_other_users_models_or_local_files():
    blend_id = str(uuid4())
    config = {
        "job_type": "forecast",
        "season_plan": _plan().to_dict(),
        "gcs_cache_bucket": "data",
        "blend_id": blend_id,
    }
    blend = {**BLEND, "blend_output_uri": f"gs://outputs/{blend_id}/output"}
    aws_manifest.check_inputs({**config, "blend_config_snapshot": blend}, "outputs", "data")
    for change in (
        {"blend_output_uri": "gs://outputs/elsewhere/output"},
        {"model_files": {"fuxi": ["/mnt/private"]}},
        {"model_files": {"fuxi": []}},
    ):
        with pytest.raises(ValueError):
            aws_manifest.check_inputs(
                {**config, "blend_config_snapshot": {**blend, **change}}, "outputs", "data"
            )


def test_refuse_a_mismatched_or_changed_manifest():
    job_id = str(uuid4())
    data = aws_manifest.Manifest.prepare(job_id, BENCHMARK).model_dump_json().encode()
    s3 = Mock()
    s3.get_object.side_effect = lambda **_: {"Body": io.BytesIO(data)}
    with pytest.raises(ValueError, match="checksum"):
        aws_manifest.load_manifest(s3, "requests", job_id, "bad")
    with pytest.raises(ValueError, match="identity"):
        aws_manifest.load_manifest(s3, "requests", str(uuid4()), sha256(data).hexdigest())


def test_rollout_rechecks_the_store_before_loading_the_model(monkeypatch):
    plan = _plan()
    dates = list(plan.runs[0].issue_dates)
    monkeypatch.setattr(pipeline, "stored_issue_dates", lambda *_: set(dates))
    roll = Mock()
    monkeypatch.setattr(pipeline, "roll_out_issue_dates", roll)
    aws_rollout.run(
        plan,
        {"member": "fuxi", "issue_dates": [d.isoformat() for d in dates]},
        "gs://data/season-forecasts",
    )
    roll.assert_not_called()


@pytest.mark.parametrize("terminal", ["FAILED", "SUCCEEDED"])
async def test_failed_dependent_submission_supervises_gpu_until_stopped(
    user_id, monkeypatch, terminal
):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    clients.batch.submit_job.side_effect = [
        {"jobId": "paid"},
        ClientError(
            {"Error": {"Code": "ClientException"}, "ResponseMetadata": {"HTTPStatusCode": 400}},
            "SubmitJob",
        ),
    ]
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    monkeypatch.setattr(pipeline, "stored_issue_dates", lambda *_: set())
    clients.batch.terminate_job.side_effect = [ReadTimeoutError(endpoint_url="test"), None]
    job_id = insert_job(user_id, BENCHMARK, status="queued", runner="aws_batch")
    handle = runner._submit(
        *runner._prepare(
            job_id,
            {
                "job_type": "forecast",
                "season_plan": _plan().to_dict(),
                "gcs_cache_bucket": "data",
            },
        )
    )
    assert clients.batch.terminate_job.call_args.kwargs["jobId"] == "paid"
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    await job_submission._record_submission(job_id, handle)
    clients.batch.describe_jobs.side_effect = [
        {"jobs": [{"jobId": "paid", "status": status}]} for status in ("RUNNING", terminal)
    ]
    await job_manager.reconcile_jobs()
    assert clients.batch.terminate_job.call_count == 2
    clients.s3.put_object_tagging.assert_not_called()
    assert (await _row(job_id))["status"] == "queued"
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "failed"
    clients.s3.put_object_tagging.assert_called_once()


def test_recovery_tracks_only_unfinished_orphans(monkeypatch):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    gpu = {"jobName": "rollout-lost", "jobId": "paid", "status": "RUNNING"}
    pages = [[], [{"jobSummaryList": [gpu]}]]
    clients.batch.get_paginator.return_value.paginate.side_effect = pages * 2
    handle = runner.recover("lost")
    clients.batch.describe_jobs.return_value = {"jobs": [gpu]}
    assert runner._inspect(handle).status == "canceling"
    assert clients.batch.terminate_job.call_args.kwargs["jobId"] == "paid"
    gpu["status"] = "SUCCEEDED"
    assert runner.recover("lost") is None


def test_ambiguous_submission_is_never_replayed(monkeypatch):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    clients.batch.submit_job.side_effect = ReadTimeoutError(endpoint_url="test")
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    handle = runner._submit(*runner._prepare(str(uuid4()), BENCHMARK))
    assert handle.metadata["recover"]
    clients.batch.submit_job.assert_called_once()


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("SUBMITTED", "queued"),
        ("PENDING", "queued"),
        ("RUNNABLE", "queued"),
        ("STARTING", "starting"),
        ("RUNNING", "running"),
        ("FAILED", "failed"),
        ("SUCCEEDED", "complete"),
        ("UNRECOGNIZED", "unknown"),
    ],
)
def test_batch_states(state, expected):
    handle = RunnerHandle("aws_batch", "target")
    assert aws_runner._snapshot(handle, [{"jobId": "target", "status": state}]).status == expected
    assert aws_runner._snapshot(handle, []).status == "unknown"


async def _row(job_id):
    async with get_db() as conn:
        return (await conn.execute(sa.select(jobs).where(jobs.c.id == job_id))).mappings().one()


async def test_disconnected_submission_is_recovered_and_reconciled(user_id, monkeypatch):
    runner = Mock()
    runner.retire_request = AsyncMock()
    runner.recover.return_value = RunnerHandle("aws_batch", "job")
    runner.inspect = AsyncMock(
        side_effect=[ExecutionSnapshot("running"), ExecutionSnapshot("complete")]
    )
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="queued",
        runner="aws_batch",
        created_at="2020-01-01T00:00:00+00:00",
    )
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "running"
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "complete"
    runner.recover.assert_called_once_with(job_id)
    runner.retire_request.assert_awaited_once_with(job_id)


async def test_cancel_requires_provider_confirmation_and_retries_on_an_outage(user_id, monkeypatch):
    handle = RunnerHandle("aws_batch", "job")
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="canceling",
        runner="aws_batch",
        runner_handle=json.dumps(handle.as_dict()),
    )
    runner = AsyncMock()
    runner.cancel.side_effect = [TimeoutError(), None, None]
    runner.inspect.side_effect = [
        ExecutionSnapshot("running"),
        ExecutionSnapshot("running"),
        ExecutionSnapshot("failed"),
    ]
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    for expected in ("canceling", "canceling", "canceled"):
        await job_manager.reconcile_jobs()
        assert (await _row(job_id))["status"] == expected


async def test_remote_failure_does_not_publish_private_diagnostics(user_id, monkeypatch):
    handle = RunnerHandle("aws_batch", "job")
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="running",
        runner="aws_batch",
        runner_handle=json.dumps(handle.as_dict()),
    )
    runner = AsyncMock()
    runner.inspect.side_effect = [
        TimeoutError("private path"),
        ExecutionSnapshot("failed", detail="internal error"),
    ]
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "running"
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["error"] == "The run failed. Open the run log for details."


def test_publish_only_results_and_write_map_root_last(tmp_path):
    names = []
    bucket = Mock()
    bucket.blob.side_effect = lambda name: names.append(name) or Mock()
    for rel in [
        "output/data.nc",
        "figure/page.png",
        "config.json",
        "derived/map/zarr.json",
        "derived/map/tp/c/0",
        "derived/map/tp/zarr.json",
    ]:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test")
    aws_worker._publish(bucket, "job", tmp_path, {})
    assert names[-1] == "job/derived/map/zarr.json"
    assert sorted(names[:2]) == ["job/figure/page.png", "job/output/data.nc"]
    assert "job/config.json" not in names


def test_reference_threshold_and_mask_are_staged_from_cloud(tmp_path, monkeypatch):
    copied = []

    def copy(uri, pattern, keep, *, prefer):
        copied.append((uri, pattern, keep("ref_2020.nc")))
        return tmp_path / uri.split("/")[-1]

    monkeypatch.setattr(cloud_inputs, "copy_cloud_folder", copy)
    monkeypatch.setattr(
        cloud_inputs,
        "copy_cloud_files",
        lambda paths, *, prefer: {p: str(tmp_path / p.split("/")[-1]) for p in paths},
    )
    result = cloud_inputs.with_local_copies(
        {
            **BENCHMARK,
            "ref_model_config": {"file_pattern": "ref_{}.nc"},
            "romp_params": {
                "nc_mask": "gs://input/mask.nc",
                "thresh_file": "gs://input/threshold.nc",
                "ref_model_dir": "gs://input/ref",
                "file_pattern": "original_{}.nc",
                "start_date": "2020-05-01",
                "end_date": "2020-07-01",
            },
        }
    )
    assert ("gs://input/ref", "ref_*.nc", True) in copied
    assert result["romp_params"]["ref_model_dir"] == str(tmp_path / "ref")
    assert result["romp_params"]["nc_mask"] == str(tmp_path / "mask.nc")
    assert result["romp_params"]["thresh_file"] == str(tmp_path / "threshold.nc")


@pytest.mark.parametrize("leased", [False, True])
async def test_cancellation_before_dispatch_retires_only_unclaimed_input(
    user_id, monkeypatch, leased
):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    job_id = insert_job(user_id, BENCHMARK, status="queued", runner="aws_batch")
    if leased:
        assert await aws_runner._claim_submission(job_id)
    await job_manager.signal_cancel(job_id)
    await job_submission._dispatch(runner, ExecutionRequest(job_id=job_id), "Benchmark")
    assert (await _row(job_id))["status"] == ("canceling" if leased else "canceled")
    assert clients.s3.put_object_tagging.call_count == (0 if leased else 1)
    clients.batch.submit_job.assert_not_called()


@pytest.mark.parametrize("prepare_failed", [True, False])
async def test_recovered_job_keeps_its_lease_and_manifest_after_late_dispatch(
    user_id, monkeypatch, prepare_failed
):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    recovered = RunnerHandle("aws_batch", "live").as_dict()
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="running",
        runner="aws_batch",
        runner_handle=json.dumps(recovered),
    )
    if prepare_failed:
        clients.s3.put_object.side_effect = TimeoutError()
    await job_submission._dispatch(runner, ExecutionRequest(job_id=job_id), "Benchmark")
    row = await _row(job_id)
    assert row["status"] == "running" and row["runner_handle"] == recovered
    clients.batch.submit_job.assert_not_called()
    clients.s3.put_object_tagging.assert_not_called()


async def test_late_submitter_cannot_start_paid_work_after_recovery(user_id, monkeypatch):
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    monkeypatch.setattr(runner, "recover", lambda _: None)
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="queued",
        runner="aws_batch",
        created_at="2020-01-01T00:00:00+00:00",
    )
    runner._prepare(job_id, BENCHMARK)
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "failed"
    assert not await aws_runner._claim_submission(job_id)
    clients.batch.submit_job.assert_not_called()


@pytest.mark.parametrize(
    "marker, expected", [("matching", "complete"), ("", "failed"), ("wrong", "failed")]
)
async def test_missing_batch_result_uses_only_a_matching_publication_marker(
    user_id, monkeypatch, marker, expected
):
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="running",
        runner="aws_batch",
        runner_handle=json.dumps(RunnerHandle("aws_batch", "cpu").as_dict()),
    )
    runner = AsyncMock()
    missing = aws_runner._snapshot(RunnerHandle("aws_batch", "cpu"), [])
    runner.inspect.side_effect = [missing, TimeoutError(), missing]
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    storage = Mock()
    storage.read_job_text.return_value = job_id if marker == "matching" else marker
    monkeypatch.setattr(job_manager, "get_storage", lambda: storage)
    with monkeypatch.context() as previous:
        previous.setattr(job_manager, "_now", lambda: "2020-01-01T00:00:00+00:00")
        await job_manager.reconcile_jobs()
    # Provider errors cannot be used as confirmation of a missing record.
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "running"
    runner.retire_request.assert_not_awaited()
    storage.read_job_text.assert_not_called()
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == expected
    storage.read_job_text.assert_called_once_with(job_id, aws_manifest.PUBLICATION_MARKER)
    runner.retire_request.assert_awaited_once_with(job_id)


async def test_visible_job_resets_missing_record_grace_and_keeps_manifest(user_id, monkeypatch):
    handle = RunnerHandle("aws_batch", "cpu", {"rollout_id": "gpu"})
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="queued",
        runner="aws_batch",
        runner_handle=json.dumps(handle.as_dict()),
    )
    runner = _runner()
    clients = Clients(batch=Mock(), s3=Mock())
    clients.batch.describe_jobs.side_effect = [
        {"jobs": []},
        {"jobs": [{"jobId": "gpu", "status": "RUNNING"}]},
        {"jobs": []},
    ]
    monkeypatch.setattr(runner.identity, "clients", lambda: clients)
    monkeypatch.setattr(aws_runner, "get_batch_runner", lambda: runner)
    with monkeypatch.context() as previous:
        previous.setattr(job_manager, "_now", lambda: "2020-01-01T00:00:00+00:00")
        await job_manager.reconcile_jobs()
    await job_manager.reconcile_jobs()
    await job_manager.reconcile_jobs()
    assert (await _row(job_id))["status"] == "running"
    clients.s3.put_object_tagging.assert_not_called()


def test_batch_keeps_the_configured_assistant_sandbox_and_feature_flags():
    from ai_almanac.server.services.benchmark_domain import is_tool_available

    settings.job_runner = "aws_batch"
    settings.enable_run_code_sandbox = True
    settings.enable_run_code = False
    settings.code_sandbox = "modal"
    assert is_tool_available("run_code_sandbox")
    assert not is_tool_available("run_code")
    settings.code_sandbox = "off"
    assert not is_tool_available("run_code_sandbox")
    settings.code_sandbox = "modal"
    settings.enable_run_code_sandbox = False
    assert not is_tool_available("run_code_sandbox")


async def test_deferred_recovery_respects_a_fresh_submission_claim(user_id, monkeypatch):
    job_id = insert_job(
        user_id,
        BENCHMARK,
        status="queued",
        runner="aws_batch",
        created_at="2020-01-01T00:00:00+00:00",
    )
    before = dict(await _row(job_id))
    assert await aws_runner._claim_submission(job_id)
    runner = Mock()
    await job_manager._batch_handle(before, runner)
    await job_manager._batch_handle(dict(await _row(job_id)), runner)
    runner.recover.assert_not_called()
    assert (await _row(job_id))["status"] == "queued"


def test_worker_uses_federated_task_credentials_and_the_regional_sts_endpoint(monkeypatch):
    from urllib.parse import unquote, urlsplit

    from botocore.credentials import ContainerProvider, Credentials

    from ai_almanac.server.services.aws_identity import google_credentials

    audience = "//iam.googleapis.com/projects/000000000000/locations/global/workloadIdentityPools/almanac-staging-aws/providers/batch"
    monkeypatch.setenv("ALMANAC_GOOGLE_AUDIENCE", audience)
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setattr(ContainerProvider, "load", lambda _: Credentials("test", "test", "test"))
    google_credentials.cache_clear()
    try:
        token = json.loads(unquote(google_credentials().retrieve_subject_token(None)))
    finally:
        google_credentials.cache_clear()
    endpoint = urlsplit(token["url"])
    assert (endpoint.scheme, endpoint.netloc) == ("https", "sts.us-east-1.amazonaws.com")
    headers = {h["key"].lower(): h["value"] for h in token["headers"]}
    assert headers["x-goog-cloud-target-resource"] == audience
    assert headers["x-amz-security-token"] == "test"
