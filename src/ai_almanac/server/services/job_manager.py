"""Durable local job lifecycle management."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa

from ai_almanac.server.db import get_db
from ai_almanac.server.services import trajectory_sets
from ai_almanac.server.services.execution import ExecutionSnapshot
from ai_almanac.server.services.job_heartbeat import heartbeat_is_fresh
from ai_almanac.server.services.storage import get_storage
from ai_almanac.server.sync_db import lock_capacity, sync_engine
from ai_almanac.server.tables import jobs
from ai_almanac.settings import settings

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "starting", "running", "canceling")
TERMINAL_STATUSES = ("complete", "failed", "canceled")
WORKLOAD_POLL_SECONDS = 1.0
# ~5 minutes of failed Modal polls at the reconciler's 5 s tick.
UNKNOWN_POLL_ESCALATION = 60

_unknown_poll_streaks: dict[str, int] = {}

# How long a supervisor whose process is still there may go without a heartbeat
# before it counts as hung. It is counted from when the reconciler first sees the
# heartbeat stale, so time the computer spent asleep, when nothing heartbeats,
# never counts against the job.
STALE_SUPERVISOR_GRACE_SECONDS = 60

SUPERVISOR_GONE = (
    "The process running this job ended unexpectedly, for example because the "
    "computer restarted or the process was stopped. Running it again usually works."
)
SUPERVISOR_HUNG = (
    "The run stopped responding for over a minute and was stopped. "
    "The run log shows the last thing it did."
)

_stale_since: dict[str, float] = {}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _process_exists(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _stale_for(job_id: str, heartbeat_fresh: bool) -> float:
    """Seconds of reconciler time this job's heartbeat has been stale; 0 while fresh."""
    if heartbeat_fresh:
        _stale_since.pop(job_id, None)
        return 0.0
    now = time.monotonic()
    return now - _stale_since.setdefault(job_id, now)


def _forget_finished(active_ids: set[str]) -> None:
    for job_id in _stale_since.keys() - active_ids:
        del _stale_since[job_id]


def _supervisor_loss(row: dict) -> str | None:
    """Why the job's supervisor counts as lost, or None while it may still be running."""
    if not _process_exists(row.get("worker_pid")):
        _stale_since.pop(row["id"], None)
        return SUPERVISOR_GONE
    if _stale_for(row["id"], heartbeat_is_fresh(row.get("heartbeat_at"))) < (
        STALE_SUPERVISOR_GRACE_SECONDS
    ):
        return None
    _stale_since.pop(row["id"], None)
    return SUPERVISOR_HUNG


def _signal_name(number: int) -> str:
    """SIGTERM for 15; the number itself for one Python does not name, like Linux's
    real-time signals."""
    try:
        return signal.Signals(number).name
    except ValueError:
        return str(number)


def _failure_message(exit_code: int) -> str:
    """What the user is told when the run's own process exits with an error."""
    if exit_code == -signal.SIGKILL:
        return (
            "The run was killed by the system (SIGKILL), often because the computer "
            "ran out of memory. The run log shows how far it got."
        )
    if exit_code < 0:
        return (
            f"The run was stopped by signal {_signal_name(-exit_code)} from "
            "outside the platform. The run log shows how far it got."
        )
    # The log's path is on this host; the user reaches the log from the run page.
    return f"The run stopped with an error (exit code {exit_code}). The run log has the details."


class LocalProcessProvisioner:
    """Launch one detached supervisor process per job."""

    def launch(self, job_id: str) -> None:
        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            )
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            [sys.executable, "-m", "ai_almanac", "execute-job", job_id],
            **kwargs,
        )


async def launch_job(job_id: str) -> None:
    await asyncio.to_thread(LocalProcessProvisioner().launch, job_id)


async def signal_cancel(job_id: str) -> dict | None:
    """Flag an active job for cancellation (the supervisor polls this flag).

    No authorization — callers (router, runner) own the access decision.
    Returns the job row, or None if the job does not exist.
    """
    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == job_id))).mappings().fetchone()
        if not row:
            return None
        row = dict(row)
        if row["status"] in TERMINAL_STATUSES:
            return row
        result = await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == job_id)
            .values(status="canceling", cancel_requested_at=_now())
            .returning(jobs)
        )
        return dict(result.mappings().fetchone())


async def request_cancel(job_id: str, user_id: str) -> dict | None:
    """Cancel a job the user owns. Returns None if it is not theirs."""
    async with get_db() as conn:
        owned = (
            await conn.execute(
                sa.select(jobs.c.id).where(jobs.c.id == job_id, jobs.c.user_id == user_id)
            )
        ).fetchone()
    if not owned:
        return None
    return await signal_cancel(job_id)


async def _finalize_remote_job(job_id: str, status: str, error: str | None) -> None:
    async with get_db() as conn:
        result = await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == job_id, jobs.c.status.in_(ACTIVE_STATUSES))
            .values(status=status, completed_at=_now(), error=error)
            .returning(jobs.c.config_json)
        )
        row = result.mappings().fetchone()
        if status != "complete" or row is None:
            return
        config = json.loads(row["config_json"] or "{}")
        if config.get("job_type") != "forecast":
            return
        # The Modal rollout populated the shared trajectory store; record
        # coverage so later runs score against it GPU-free. Bookkeeping only —
        # never fail an otherwise-successful forecast over it.
        try:
            await trajectory_sets.mark_coverage_from_config(conn, config)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to mark trajectory coverage for %s", job_id)


async def _modal_failure_log(job_id: str) -> str:
    """Build a failure message, enriched with the tail of the GCS run log."""
    try:
        log = await asyncio.to_thread(get_storage().read_log, job_id)
    except Exception:  # noqa: BLE001 — the log is best-effort enrichment
        return "Modal job failed."
    tail = "\n".join(log.strip().splitlines()[-20:])
    return f"Modal job failed.\n\nLast run log lines:\n{tail}" if tail else "Modal job failed."


async def _reconcile_modal_job(row: dict) -> None:
    """Track a Modal-backed job by polling the runner (no local supervisor)."""
    handle_data = row.get("runner_handle")
    if not handle_data:
        return  # submitted but no handle persisted yet; pick it up next tick

    from ai_almanac.server.services.execution import RunnerHandle
    from ai_almanac.server.services.modal_runner import get_modal_runner

    handle = RunnerHandle.from_dict(handle_data)
    runner = get_modal_runner()

    if row["status"] == "canceling":
        try:
            await runner.cancel(handle)
        except Exception:  # noqa: BLE001 — finalize regardless of cancel outcome
            logger.exception("Failed to cancel Modal job %s", row["id"])
        await _finish_modal_job(row["id"], "canceled", None)
        return

    snapshot = await runner.inspect(handle)
    _track_unknown_polls(row["id"], snapshot)
    if snapshot.status == "complete":
        await _finish_modal_job(row["id"], "complete", None)
    elif snapshot.status == "failed":
        await _finish_modal_job(row["id"], "failed", await _modal_failure_log(row["id"]))
    # running/unknown: leave the job active for the next reconcile pass


def _track_unknown_polls(job_id: str, snapshot: ExecutionSnapshot) -> None:
    """Log polls that could not reach Modal, escalating a streak to an error.

    An unknown poll leaves the job active, so without this a job whose status
    can never be read would poll forever unnoticed.
    """
    if snapshot.status != "unknown":
        _unknown_poll_streaks.pop(job_id, None)
        return
    streak = _unknown_poll_streaks.get(job_id, 0) + 1
    _unknown_poll_streaks[job_id] = streak
    log = logger.error if streak % UNKNOWN_POLL_ESCALATION == 0 else logger.warning
    log(
        "Could not read Modal status for job %s (%d consecutive polls): %s",
        job_id,
        streak,
        snapshot.detail,
    )


async def _finish_modal_job(job_id: str, status: str, error: str | None) -> None:
    """Finalize the job, then follow or stop a day-level blend it started."""
    from ai_almanac.server.services import day_level_blends

    _unknown_poll_streaks.pop(job_id, None)
    await _finalize_remote_job(job_id, status, error)
    await day_level_blends.hand_off(job_id, status)


async def reconcile_jobs() -> None:
    """Recover queued jobs and finalize supervisors that disappeared."""
    async with get_db() as conn:
        rows = (
            (
                await conn.execute(
                    sa.select(
                        jobs.c.id,
                        jobs.c.status,
                        jobs.c.runner,
                        jobs.c.runner_handle,
                        jobs.c.worker_pid,
                        jobs.c.workload_pid,
                        jobs.c.process_group_id,
                        jobs.c.heartbeat_at,
                    ).where(jobs.c.status.in_(ACTIVE_STATUSES))
                )
            )
            .mappings()
            .fetchall()
        )

    _forget_finished({row["id"] for row in rows})
    for raw in rows:
        row = dict(raw)
        # Remote runners have no local supervisor; reconcile them from the
        # backend instead of process liveness.
        if row.get("runner") == "modal":
            await _reconcile_modal_job(row)
            continue
        loss = _supervisor_loss(row)
        if row["status"] == "queued":
            if loss is None:
                continue
            async with get_db() as conn:
                await conn.execute(
                    sa.update(jobs)
                    .where(jobs.c.id == row["id"], jobs.c.status == "queued")
                    .values(worker_id=None, worker_pid=None, heartbeat_at=None)
                )
            await launch_job(row["id"])
            continue
        if loss is None:
            continue
        _terminate_process_group(row.get("process_group_id"), row.get("workload_pid"))
        final_status = "canceled" if row["status"] == "canceling" else "failed"
        error = None if final_status == "canceled" else loss
        async with get_db() as conn:
            await conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.id == row["id"],
                    jobs.c.status.in_(("starting", "running", "canceling")),
                )
                .values(status=final_status, completed_at=_now(), error=error)
            )


def _register_supervisor(engine, job_id: str, worker_id: str) -> bool:
    with engine.begin() as conn:
        lock_capacity(conn)
        row = (
            conn.execute(
                sa.select(
                    jobs.c.status,
                    jobs.c.worker_id,
                    jobs.c.worker_pid,
                    jobs.c.heartbeat_at,
                ).where(jobs.c.id == job_id)
            )
            .mappings()
            .fetchone()
        )
        if not row or row["status"] not in ("queued", "canceling"):
            return False
        if row["status"] == "canceling":
            conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(status="canceled", completed_at=_now())
            )
            return False
        if (
            row["worker_id"]
            and row["worker_id"] != worker_id
            and _process_exists(row["worker_pid"])
            and heartbeat_is_fresh(row["heartbeat_at"])
        ):
            return False
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == job_id)
            .values(worker_id=worker_id, worker_pid=os.getpid(), heartbeat_at=_now())
        )
        return True


def _claim_capacity(engine, job_id: str, worker_id: str) -> bool:
    with engine.begin() as conn:
        lock_capacity(conn)
        row = (
            conn.execute(sa.select(jobs.c.status, jobs.c.worker_id).where(jobs.c.id == job_id))
            .mappings()
            .fetchone()
        )
        if not row or row["status"] not in ("queued", "canceling"):
            return False
        if row["status"] == "canceling":
            conn.execute(
                sa.update(jobs)
                .where(jobs.c.id == job_id)
                .values(status="canceled", completed_at=_now())
            )
            return False
        if row["worker_id"] != worker_id:
            return False
        # Only jobs whose supervisor is still heartbeating consume capacity;
        # a crashed job must not block the queue until reconciliation runs.
        active_rows = conn.execute(
            sa.select(jobs.c.heartbeat_at).where(
                jobs.c.status.in_(("starting", "running")), jobs.c.id != job_id
            )
        ).fetchall()
        active = sum(1 for (heartbeat,) in active_rows if heartbeat_is_fresh(heartbeat))
        if active >= settings.max_local_jobs:
            return False
        now = _now()
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == job_id)
            .values(
                status="starting",
                worker_id=worker_id,
                worker_pid=os.getpid(),
                heartbeat_at=now,
                started_at=sa.func.coalesce(jobs.c.started_at, now),
            )
        )
        return True


def _heartbeat(engine, job_id: str, worker_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == job_id, jobs.c.worker_id == worker_id)
            .values(heartbeat_at=_now())
        )


def _cancel_requested(engine, job_id: str) -> bool:
    with engine.begin() as conn:
        row = conn.execute(
            sa.select(jobs.c.cancel_requested_at).where(jobs.c.id == job_id)
        ).fetchone()
    return bool(row and row[0])


def execute_job(job_id: str) -> None:
    """Supervisor entry point. Runs independently from the API server."""
    worker_id = str(uuid.uuid4())
    engine = sync_engine()
    try:
        if not _register_supervisor(engine, job_id, worker_id):
            return
        while not _claim_capacity(engine, job_id, worker_id):
            with engine.begin() as conn:
                row = conn.execute(sa.select(jobs.c.status).where(jobs.c.id == job_id)).fetchone()
                if not row or row[0] != "queued":
                    return
                conn.execute(
                    sa.update(jobs)
                    .where(jobs.c.id == job_id, jobs.c.worker_id == worker_id)
                    .values(heartbeat_at=_now())
                )
            time.sleep(WORKLOAD_POLL_SECONDS)

        log_path = get_storage().log_path(job_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("")
        # The job is already `starting`, so chat turns are refused from here
        # on; the model wakes lazily on the first turn after the job ends.
        if _is_forecast_job(engine, job_id):
            _park_local_llm(engine, job_id, worker_id, log_path)
        workload = _start_workload(job_id, log_path)
        pgid = workload.pid
        with engine.begin() as conn:
            conn.execute(
                sa.update(jobs)
                .where(*_still_active(job_id), jobs.c.worker_id == worker_id)
                .values(
                    status="running",
                    workload_pid=workload.pid,
                    process_group_id=pgid,
                    heartbeat_at=_now(),
                )
            )

        canceled = False
        while workload.poll() is None:
            if _cancel_requested(engine, job_id):
                canceled = True
                _terminate_process_group(pgid, workload.pid)
                break
            _heartbeat(engine, job_id, worker_id)
            time.sleep(WORKLOAD_POLL_SECONDS)

        try:
            exit_code = workload.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill_process_group(pgid, workload.pid)
            exit_code = workload.wait()

        if canceled:
            status, error = "canceled", None
        elif exit_code == 0:
            status, error = "complete", None
        else:
            status, error = "failed", _failure_message(exit_code)
        now = _now()
        with engine.begin() as conn:
            conn.execute(
                sa.update(jobs)
                .where(*_still_active(job_id), jobs.c.worker_id == worker_id)
                .values(
                    status=status,
                    completed_at=now,
                    heartbeat_at=now,
                    exit_code=exit_code,
                    error=error,
                )
            )
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(
                sa.update(jobs)
                .where(*_still_active(job_id))
                .values(
                    status="failed",
                    completed_at=_now(),
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
        raise


def _still_active(job_id: str) -> tuple:
    """Where clauses that let only the first final status stick, so a supervisor
    finishing after the reconciler gave up on it cannot rewrite why the job ended."""
    return (jobs.c.id == job_id, jobs.c.status.in_(ACTIVE_STATUSES))


def _is_forecast_job(engine, job_id: str) -> bool:
    with engine.connect() as conn:
        row = conn.execute(sa.select(jobs.c.config_json).where(jobs.c.id == job_id)).fetchone()
    try:
        return json.loads((row and row[0]) or "{}").get("job_type") == "forecast"
    except json.JSONDecodeError:
        return False


def _park_local_llm(
    engine, job_id: str, worker_id: str, log_path: Path, *, poll_interval: float = 1.0
) -> None:
    """Release the managed chat model's memory before a forecast claims the GPU.

    Parking can wait minutes (draining a reply, or a chat-triggered wake that
    holds the model lock), so it runs in a thread while this loop keeps the
    heartbeat fresh — a stale one would get the job reconciled as crashed.
    """
    from concurrent.futures import ThreadPoolExecutor

    from ai_almanac.server.services import local_llm

    if not local_llm.is_managed():
        return
    with log_path.open("a") as log, ThreadPoolExecutor(max_workers=1) as pool:
        log.write("==> Parking the local assistant model to free GPU memory...\n")
        log.flush()
        future = pool.submit(local_llm.park_for_gpu_job)
        while True:
            try:
                result = future.result(timeout=poll_interval)
                break
            except TimeoutError:
                _heartbeat(engine, job_id, worker_id)
        log.write(f"==> {result.detail}\n")


def _start_workload(job_id: str, log_path: Path) -> subprocess.Popen:
    log_file = log_path.open("a")
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": log_file,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(
        [sys.executable, "-m", "ai_almanac", "run-job-workload", job_id],
        **kwargs,
    )
    log_file.close()
    return process


def _terminate_process_group(pgid: int | None, pid: int | None) -> None:
    try:
        if os.name == "nt":
            if pid:
                os.kill(pid, signal.SIGTERM)
        elif pgid:
            os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def _kill_process_group(pgid: int | None, pid: int | None) -> None:
    try:
        if os.name == "nt":
            if pid:
                os.kill(pid, signal.SIGTERM)
        elif pgid:
            os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
