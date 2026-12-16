"""Run compute on AWS Batch. The API owns job state, the workers never access SQL."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256

import sqlalchemy as sa
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, ValidationError

from ai_almanac.server.db import get_db
from ai_almanac.server.services.aws_identity import Clients, CloudRunIdentity
from ai_almanac.server.services.aws_manifest import Manifest, check_inputs, manifest_key
from ai_almanac.server.services.execution import (
    ExecutionRequest,
    ExecutionSnapshot,
    RunnerCapabilities,
    RunnerHandle,
)
from ai_almanac.server.tables import jobs
from ai_almanac.settings import settings

logger = logging.getLogger(__name__)
RUNNER = "aws_batch"
TERMINAL = {"SUCCEEDED", "FAILED"}
MISSING_JOB = "Job not found in Batch"


class BatchConfig(BaseModel):
    model_config = ConfigDict(str_min_length=1, frozen=True)
    region: str
    role_arn: str
    bucket: str
    cpu_queue: str
    gpu_queue: str
    benchmark: str
    blend: str
    forecast: str
    rollout: str


class BatchUnavailable(RuntimeError):
    pass


class SubmissionSuperseded(BatchUnavailable):
    """Recovery or another submitter already owns this run."""


@lru_cache(maxsize=2)
def _runner(raw: str) -> BatchRunner:
    try:
        return BatchRunner(BatchConfig.model_validate_json(raw))
    except ValidationError:
        raise BatchUnavailable("The remote job service is not configured.") from None


def get_batch_runner() -> BatchRunner:
    if (
        settings.storage_backend != "gcs"
        or not settings.gcs_outputs_bucket
        or not settings.gcs_data_bucket
    ):
        raise BatchUnavailable("The remote job service requires cloud storage.")
    return _runner(settings.aws_batch_config)


def validate_inputs(config: dict) -> None:
    check_inputs(config, settings.gcs_outputs_bucket, settings.gcs_data_bucket)


def _snapshot(handle: RunnerHandle, details: list[dict]) -> ExecutionSnapshot:
    by_id = {item["jobId"]: item for item in details}
    final = by_id.get(handle.external_id)
    if not final:
        return ExecutionSnapshot("unknown", detail=MISSING_JOB)
    state = final["status"]
    if state == "SUCCEEDED":
        return ExecutionSnapshot("complete", exit_code=0)
    if state == "FAILED":
        return ExecutionSnapshot("failed", exit_code=final.get("container", {}).get("exitCode"))
    rollout = by_id.get(handle.metadata.get("rollout_id"), {})
    active_children = rollout.get("arrayProperties", {}).get("statusSummary", {}).get("RUNNING", 0)
    if (
        state == "RUNNING"
        or rollout.get("status") == "RUNNING"
        or rollout.get("startedAt")
        or active_children
    ):
        return ExecutionSnapshot("running")
    if state == "STARTING" or rollout.get("status") == "STARTING":
        return ExecutionSnapshot("starting")
    if state in ("SUBMITTED", "PENDING", "RUNNABLE"):
        return ExecutionSnapshot("queued")
    return ExecutionSnapshot("unknown", detail="Unrecognized Batch state")


def _ids(handle: RunnerHandle) -> list[str]:
    return [handle.external_id] + (
        [str(handle.metadata["rollout_id"])] if handle.metadata.get("rollout_id") else []
    )


async def _claim_submission(job_id: str) -> bool:
    """Fence out a late submitter after recovery has taken ownership of the row."""
    async with get_db() as conn:
        claimed = await conn.execute(
            sa.update(jobs)
            .where(
                jobs.c.id == job_id,
                jobs.c.runner == RUNNER,
                jobs.c.status == "queued",
                jobs.c.heartbeat_at.is_(None),
                jobs.c.runner_handle.is_(None),
            )
            .values(heartbeat_at=datetime.now(UTC).isoformat())
            .returning(jobs.c.id)
        )
        return claimed.scalar_one_or_none() is not None


class BatchRunner:
    name = RUNNER
    capabilities = RunnerCapabilities(cancel=True, streaming_logs=True)

    def __init__(self, config: BatchConfig):
        self.config = config
        self.identity = CloudRunIdentity(config.region, config.role_arn)

    async def submit(self, request: ExecutionRequest) -> RunnerHandle:
        async with get_db() as conn:
            raw = (
                await conn.execute(sa.select(jobs.c.config_json).where(jobs.c.id == request.job_id))
            ).scalar_one()
        config = json.loads(raw)
        validate_inputs(config)
        prepared = await asyncio.to_thread(self._prepare, request.job_id, config)
        if not await _claim_submission(request.job_id):
            async with get_db() as conn:
                # No submitter or recovery lease ever owned this canceled request.
                canceled = await conn.scalar(
                    sa.update(jobs)
                    .where(
                        jobs.c.id == request.job_id,
                        jobs.c.runner == RUNNER,
                        jobs.c.status == "canceling",
                        jobs.c.runner_handle.is_(None),
                        jobs.c.heartbeat_at.is_(None),
                    )
                    .values(status="canceled", completed_at=datetime.now(UTC).isoformat())
                    .returning(jobs.c.id)
                )
                completed = await conn.scalar(
                    sa.select(jobs.c.completed_at).where(jobs.c.id == request.job_id)
                )
            if canceled or completed:
                await self.retire_request(request.job_id)
            raise SubmissionSuperseded("The submission is no longer active.")
        try:
            return await asyncio.to_thread(self._submit, *prepared)
        except ClientError:
            # Ambiguous submissions return a recovery handle and still need their input.
            await self.retire_request(request.job_id)
            raise

    async def retire_request(self, job_id: str) -> None:
        """Make a finished job's private input eligible for S3 lifecycle cleanup."""

        def retire():
            self.identity.clients().s3.put_object_tagging(
                Bucket=self.config.bucket,
                Key=manifest_key(job_id),
                Tagging={"TagSet": [{"Key": "retired", "Value": "true"}]},
            )

        try:
            await asyncio.to_thread(retire)
        except Exception as exc:
            # A cleanup failure must not change the outcome of a completed job.
            logger.warning("Could not retire Batch request for %s (%s)", job_id, type(exc).__name__)

    def _prepare(self, job_id: str, config: dict) -> tuple[Clients, dict, Manifest]:
        manifest = Manifest.prepare(job_id, config)
        clients = self.identity.clients()
        data = manifest.model_dump_json().encode()
        clients.s3.put_object(
            Bucket=self.config.bucket,
            Key=manifest_key(job_id),
            Body=data,
            ContentType="application/json",
            ServerSideEncryption="AES256",
            IfNoneMatch="*",
        )
        return clients, {"job_id": job_id, "digest": sha256(data).hexdigest()}, manifest

    def _submit(self, clients: Clients, parameters: dict, manifest: Manifest) -> RunnerHandle:
        try:
            return self._schedule(clients, parameters, manifest)
        except (BotoCoreError, ClientError) as exc:
            if (
                isinstance(exc, ClientError)
                and exc.response["ResponseMetadata"]["HTTPStatusCode"] < 500
            ):
                raise
            # A lost response is not a rejection. Reconcile by name, never submit twice.
            logger.warning(
                "Unconfirmed Batch submission for %s (%s)", manifest.job_id, type(exc).__name__
            )
            return RunnerHandle(RUNNER, "", {"recover": True})

    def _schedule(self, clients: Clients, parameters: dict, manifest: Manifest) -> RunnerHandle:
        kind = manifest.config.get("job_type", "benchmark")
        definition = {
            "benchmark": self.config.benchmark,
            "blend": self.config.blend,
            "forecast": self.config.forecast,
        }[kind]
        common = {"parameters": parameters, "tags": {"almanac": self.config.bucket}}
        metadata = {}
        depends = []
        size = len(manifest.rollouts)
        if size:
            gpu = clients.batch.submit_job(
                jobName=f"rollout-{manifest.job_id}",
                jobQueue=self.config.gpu_queue,
                jobDefinition=self.config.rollout,
                **({"arrayProperties": {"size": size}} if size > 1 else {}),
                **common,
            )
            metadata["rollout_id"] = gpu["jobId"]
            depends.append({"jobId": gpu["jobId"]})
        try:
            result = clients.batch.submit_job(
                jobName=f"publish-{manifest.job_id}",
                jobQueue=self.config.cpu_queue,
                jobDefinition=definition,
                dependsOn=depends,
                **common,
            )
        except ClientError as exc:
            if depends and exc.response["ResponseMetadata"]["HTTPStatusCode"] < 500:
                rollout_id = metadata["rollout_id"]
                try:
                    clients.batch.terminate_job(jobId=rollout_id, reason="Dependent job rejected")
                except (ClientError, BotoCoreError):
                    logger.warning("Unconfirmed stop for unpublished rollout %s", rollout_id)
                # TerminateJob only requests a stop. Keep supervising the paid work.
                return RunnerHandle(RUNNER, rollout_id, {"orphaned_rollout": True})
            raise
        return RunnerHandle(RUNNER, result["jobId"], metadata)

    async def inspect(self, handle: RunnerHandle) -> ExecutionSnapshot:
        return await asyncio.to_thread(self._inspect, handle)

    def _inspect(self, handle: RunnerHandle) -> ExecutionSnapshot:
        batch = self.identity.clients().batch
        details = batch.describe_jobs(jobs=_ids(handle))["jobs"]
        snapshot = _snapshot(handle, details)
        if handle.metadata.get("orphaned_rollout") and details:
            if details[0]["status"] in TERMINAL:
                # A completed GPU rollout alone never published a forecast.
                return ExecutionSnapshot("failed")
            batch.terminate_job(jobId=handle.external_id, reason="No dependent publication job")
            return ExecutionSnapshot("canceling")
        if snapshot.detail == MISSING_JOB and any(job["status"] not in TERMINAL for job in details):
            # The dependency still needs this manifest, even if the CPU job isn't visible.
            return ExecutionSnapshot("running")
        if snapshot.status == "failed":
            for job in details:
                if (
                    job["jobId"] == handle.metadata.get("rollout_id")
                    and job["status"] not in TERMINAL
                ):
                    batch.terminate_job(jobId=job["jobId"], reason="Publication failed")
                    return ExecutionSnapshot("canceling")
        return snapshot

    async def cancel(self, handle: RunnerHandle) -> None:
        await asyncio.to_thread(self._cancel, handle)

    def _cancel(self, handle: RunnerHandle) -> None:
        batch = self.identity.clients().batch
        for external_id in _ids(handle):
            batch.terminate_job(jobId=external_id, reason="User canceled this run")

    def recover(self, job_id: str) -> RunnerHandle | None:
        """Find a submission whose process died before recording the response."""
        batch = self.identity.clients().batch

        def lookup(queue: str, name: str) -> dict | None:
            pages = batch.get_paginator("list_jobs").paginate(
                jobQueue=queue, filters=[{"name": "JOB_NAME", "values": [name]}]
            )
            for page in pages:
                for job in page["jobSummaryList"]:
                    if job["jobName"] == name and "index" not in job.get("arrayProperties", {}):
                        return job
            return None

        final = lookup(self.config.cpu_queue, f"publish-{job_id}")
        if final:
            job = batch.describe_jobs(jobs=[final["jobId"]])["jobs"][0]
            deps = job.get("dependsOn", [])
            return RunnerHandle(
                RUNNER, job["jobId"], {"rollout_id": deps[0]["jobId"]} if deps else {}
            )
        rollout = lookup(self.config.gpu_queue, f"rollout-{job_id}")
        if rollout and rollout["status"] not in TERMINAL:
            return RunnerHandle(RUNNER, rollout["jobId"], {"orphaned_rollout": True})
        return None
