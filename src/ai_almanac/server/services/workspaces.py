"""Workspaces: per-user projects that view the user's provenance ledger (D1).

A workspace owns no provenance. ``workspace_items`` is the set of artifacts and
jobs a project has pulled in, with the labels the model uses as handles there.
Adding an artifact or job to a second workspace is a new item, never a copy or
a new step; deleting items never touches the ledger (``services/ledger.py``).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import sqlalchemy as sa

from ai_almanac.server import tables
from ai_almanac.server.db import get_db

from . import (
    data_sources,
    job_access,
    job_history,
    ledger,
    provenance,
    run_summaries,
    workspace_display,
    workspace_settings,
)

logger = logging.getLogger(__name__)

WORKSPACE_KIND = "workspace"
# What a workspace is called until its owner names it.
UNTITLED_NAME = "Untitled workspace"
NOT_IN_CONVERSATION = "This workspace is not available in this conversation."

# The most runs offered for adding to a workspace at once, newest first.
ADDABLE_JOBS_LIMIT = 200
LABEL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
ARTIFACT_ITEM = "artifact"
JOB_ITEM = "job"
ADDED_BY_USER = "user"
ADDED_BY_ASSISTANT = "assistant"
# The kinds of job a workspace lists as a run.
RUN_JOB_TYPES = ("benchmark", "blend", "forecast")


class WorkspaceError(ValueError):
    """User-facing failure in a workspace operation."""


class UnreadableJob(WorkspaceError):
    """A job the workspace's owner may not read, so the workspace may not hold it."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _rows(result) -> list[dict]:
    return [dict(row) for row in result.mappings().fetchall()]


def safe_label(candidate: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", candidate).strip("._-") or "artifact"
    return cleaned[:64]


def job_file_label(filename: str) -> str:
    return safe_label(Path(filename).stem.lower())


# --- workspaces ---------------------------------------------------------------


async def create_workspace(
    user_id: str,
    name: str,
    description: str = "",
    settings: workspace_settings.WorkspaceSettings | None = None,
) -> dict:
    """A new workspace, with the area and season chosen for it when there are any."""
    name = name.strip()
    if not name:
        raise WorkspaceError("Workspace name is required")
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "name": name[:120],
        "description": description.strip()[:2000],
        "settings_json": workspace_settings.serialize(settings) if settings else None,
        "created_at": _now(),
        "updated_at": _now(),
    }
    async with get_db() as conn:
        await conn.execute(tables.workspaces.insert().values(**row))
    return row


async def blank_workspace(user_id: str) -> dict:
    """A workspace to start afresh in: the user's untouched untitled one when they have
    one, so starting over and walking away does not leave a trail of empty workspaces."""
    for candidate in await _untouched_untitled(user_id):
        if not await _holds_anything(candidate["id"]):
            return candidate
    return await create_workspace(user_id, UNTITLED_NAME)


async def _untouched_untitled(user_id: str) -> list[dict]:
    """The user's workspaces still as a blank one is made: untitled, undescribed, unset."""
    ws = tables.workspaces
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(ws)
            .where(
                ws.c.user_id == user_id,
                ws.c.name == UNTITLED_NAME,
                ws.c.description == "",
                ws.c.settings_json.is_(None),
            )
            .order_by(ws.c.updated_at.desc())
        )
        return _rows(result)


async def _holds_anything(workspace_id: str) -> bool:
    """Whether the workspace has a run, a file, or a word said in its conversation."""
    items = tables.workspace_items
    async with get_db() as conn:
        item = await conn.execute(
            sa.select(items.c.workspace_id).where(items.c.workspace_id == workspace_id).limit(1)
        )
        if item.first() is not None:
            return True
        has_messages = await conn.execute(
            sa.text(
                "SELECT 1 FROM chat_sessions WHERE scope->>'kind' = :kind AND scope->>'key' = :key "
                "AND comparison_id IS NULL AND json_array_length(transcript) > 0 LIMIT 1"
            ),
            {"kind": WORKSPACE_KIND, "key": workspace_id},
        )
        return has_messages.first() is not None


async def describe_workspace(
    workspace_id: str, name: str | None = None, description: str | None = None
) -> dict:
    """Renames the workspace or rewrites its description; a field left out keeps its value."""
    changes: dict[str, str] = {}
    if name is not None:
        if not name.strip():
            raise WorkspaceError("Workspace name is required")
        changes["name"] = name.strip()[:120]
    if description is not None:
        changes["description"] = description.strip()[:2000]
    async with get_db() as conn:
        await conn.execute(
            tables.workspaces.update()
            .where(tables.workspaces.c.id == workspace_id)
            .values(**changes, updated_at=_now())
        )
        result = await conn.execute(
            sa.select(tables.workspaces).where(tables.workspaces.c.id == workspace_id)
        )
        return _rows(result)[0]


async def list_workspaces(user_id: str) -> list[dict]:
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(tables.workspaces)
            .where(tables.workspaces.c.user_id == user_id)
            .order_by(tables.workspaces.c.updated_at.desc())
        )
        return _rows(result)


def _count_workspace_runs(
    rows: Sequence[tuple[str, str, str | None, str]],
) -> dict[str, tuple[int, int]]:
    runs_by_ws: dict[str, set[str]] = {}
    failed_by_ws: dict[str, set[str]] = {}
    for workspace_id, job_id, run_id, status in rows:
        run_key = run_id or job_id
        runs_by_ws.setdefault(workspace_id, set()).add(run_key)
        if status == "failed":
            failed_by_ws.setdefault(workspace_id, set()).add(run_key)
    return {
        ws_id: (len(run_keys), len(failed_by_ws.get(ws_id, ())))
        for ws_id, run_keys in runs_by_ws.items()
    }


async def workspace_run_counts(workspace_ids: Sequence[str]) -> dict[str, tuple[int, int]]:
    """workspace id → (run_count, failed_run_count) in one query, grouping jobs by run_id."""
    if not workspace_ids:
        return {}
    items, jobs = tables.workspace_items, tables.jobs
    async with get_db() as conn:
        rows = (
            await conn.execute(
                sa.select(items.c.workspace_id, jobs.c.id, jobs.c.run_id, jobs.c.status)
                .join(jobs, items.c.job_id == jobs.c.id)
                .where(
                    items.c.workspace_id.in_(workspace_ids),
                    items.c.item_kind == JOB_ITEM,
                )
            )
        ).fetchall()
    return _count_workspace_runs(rows)


async def get_workspace(workspace_id: str, user_id: str) -> dict | None:
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(tables.workspaces).where(
                tables.workspaces.c.id == workspace_id, tables.workspaces.c.user_id == user_id
            )
        )
        rows = _rows(result)
    return rows[0] if rows else None


async def require_workspace(workspace_id: str, user_id: str) -> dict:
    workspace = await get_workspace(workspace_id, user_id)
    if workspace is None:
        raise WorkspaceError("Workspace not found")
    return workspace


async def touch(workspace_id: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            tables.workspaces.update()
            .where(tables.workspaces.c.id == workspace_id)
            .values(updated_at=_now())
        )


async def delete_workspace(workspace_id: str, user_id: str) -> None:
    """Delete a workspace and its conversation, follow-ups and item links.

    Jobs, artifacts and provenance steps belong to the owner's account and append-only
    ledger rather than any single workspace, so deleting a workspace leaves them intact.
    """
    from .chat_artifacts import delete_chat_figure_artifact

    await require_workspace(workspace_id, user_id)
    artifact_keys: list[str] = []
    async with get_db() as conn:
        await conn.execute(
            tables.workspace_items.delete().where(
                tables.workspace_items.c.workspace_id == workspace_id
            )
        )
        await conn.execute(
            tables.workspace_analyses.delete().where(
                tables.workspace_analyses.c.workspace_id == workspace_id
            )
        )
        await conn.execute(
            tables.workspace_hidden_analyses.delete().where(
                tables.workspace_hidden_analyses.c.workspace_id == workspace_id
            )
        )
        await conn.execute(
            tables.follow_ups.delete().where(tables.follow_ups.c.workspace_id == workspace_id)
        )
        session_ids = list(
            (
                await conn.execute(
                    sa.text(
                        "SELECT id FROM chat_sessions"
                        " WHERE user_id = :uid AND scope->>'kind' = :kind AND scope->>'key' = :key"
                    ),
                    {"uid": user_id, "kind": WORKSPACE_KIND, "key": workspace_id},
                )
            ).scalars()
        )
        if session_ids:
            key_rows = await conn.execute(
                sa.text(
                    "SELECT storage_key FROM chat_artifacts WHERE session_id IN :sids"
                ).bindparams(sa.bindparam("sids", expanding=True)),
                {"sids": session_ids},
            )
            artifact_keys = [key for key in key_rows.scalars() if key]
            await conn.execute(
                sa.text("DELETE FROM chat_artifacts WHERE session_id IN :sids").bindparams(
                    sa.bindparam("sids", expanding=True)
                ),
                {"sids": session_ids},
            )
            await conn.execute(
                sa.text(
                    "DELETE FROM chat_sessions WHERE id IN :sids AND user_id = :uid"
                ).bindparams(sa.bindparam("sids", expanding=True)),
                {"sids": session_ids, "uid": user_id},
            )
        await conn.execute(
            tables.workspaces.delete().where(
                tables.workspaces.c.id == workspace_id,
                tables.workspaces.c.user_id == user_id,
            )
        )
    for storage_key in artifact_keys:
        try:
            await delete_chat_figure_artifact(storage_key)
        except Exception:  # noqa: BLE001 — best-effort cleanup after DB delete commits
            logger.warning("Could not delete chat figure %s for deleted workspace", storage_key)


# --- artifact items -----------------------------------------------------------


async def _labels(conn, workspace_id: str) -> dict[str, str]:
    """artifact_id → label for every artifact item in the workspace."""
    items = tables.workspace_items
    result = await conn.execute(
        sa.select(items.c.artifact_id, items.c.label).where(
            items.c.workspace_id == workspace_id, items.c.item_kind == ARTIFACT_ITEM
        )
    )
    return dict(result.fetchall())


async def labels(workspace_id: str) -> dict[str, str]:
    async with get_db() as conn:
        return await _labels(conn, workspace_id)


def _free_label(label: str, taken: set[str]) -> str:
    if label not in taken:
        return label
    for index in range(2, 1000):
        candidate = f"{label[:60]}_{index}"
        if candidate not in taken:
            return candidate
    raise WorkspaceError(f"Too many artifacts labelled {label}")


@dataclass(frozen=True)
class NewItem:
    """How a file enters a workspace: its handle, and optionally its name and whether
    it supports a result rather than being one."""

    label: str
    title: str | None = None
    supporting: bool = False


def _new_item(entry: str | NewItem) -> NewItem:
    return entry if isinstance(entry, NewItem) else NewItem(entry)


async def add_artifacts(
    workspace_id: str, entries: Sequence[tuple[dict, str | NewItem]]
) -> list[str]:
    """Pull artifacts into the workspace; returns each one's label, in order.

    An artifact already in the workspace keeps the label, name and role it has.
    """
    items = [(artifact, _new_item(entry)) for artifact, entry in entries]
    for _, item in items:
        if not LABEL_RE.match(item.label):
            raise WorkspaceError(f"Invalid artifact label: {item.label!r}")
    async with get_db() as conn:
        existing = await _labels(conn, workspace_id)
        taken = set(existing.values())
        for artifact, item in items:
            if artifact["id"] in existing:
                continue
            chosen = _free_label(item.label, taken)
            await conn.execute(
                tables.workspace_items.insert().values(
                    id=str(uuid.uuid4()),
                    workspace_id=workspace_id,
                    item_kind=ARTIFACT_ITEM,
                    artifact_id=artifact["id"],
                    label=chosen,
                    title=parse_title(item.title) if item.title else None,
                    supporting=item.supporting,
                    added_at=_now(),
                )
            )
            existing[artifact["id"]] = chosen
            taken.add(chosen)
    await touch(workspace_id)
    return [existing[artifact["id"]] for artifact, _ in items]


# A name the user reads: one line, short enough for a results row.
MAX_TITLE_LENGTH = 80


def parse_title(text: str) -> str:
    title = " ".join(text.split()).strip(" \"'`")
    if not title:
        raise WorkspaceError("A name cannot be empty")
    if len(title) > MAX_TITLE_LENGTH:
        raise WorkspaceError(f"Keep names to {MAX_TITLE_LENGTH} characters")
    return title


async def rename_artifact(workspace_id: str, artifact_id: str, title: str | None) -> bool:
    """Name a file in this workspace; None goes back to the name from its filename."""
    items = tables.workspace_items
    async with get_db() as conn:
        result = await conn.execute(
            items.update()
            .where(items.c.workspace_id == workspace_id, items.c.artifact_id == artifact_id)
            .values(title=parse_title(title) if title is not None else None)
        )
    return result.rowcount > 0


NamedBy = Literal["assistant", "user"]


async def list_analyses(workspace_id: str) -> list[dict]:
    analyses = tables.workspace_analyses
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(analyses.c.turn_id, analyses.c.title, analyses.c.named_by).where(
                analyses.c.workspace_id == workspace_id
            )
        )
        return _rows(result)


async def name_analysis(
    workspace_id: str, turn_id: str, title: str | None, named_by: NamedBy
) -> dict | None:
    """Name the files a turn made. The assistant names only analyses nobody has named,
    so it never undoes a user's rename; None clears the name. Returns the analysis."""
    analyses = tables.workspace_analyses
    key = (analyses.c.workspace_id == workspace_id) & (analyses.c.turn_id == turn_id)
    async with get_db() as conn:
        current = (await conn.execute(sa.select(analyses.c.named_by).where(key))).scalar()
        if named_by == "assistant" and current is not None:
            return None
        await conn.execute(analyses.delete().where(key))
        if title is None:
            return None
        row = {
            "workspace_id": workspace_id,
            "turn_id": turn_id,
            "title": parse_title(title),
            "named_by": named_by,
            "updated_at": _now(),
        }
        await conn.execute(analyses.insert().values(**row))
    return {key: row[key] for key in ("turn_id", "title", "named_by")}


async def hidden_analyses(workspace_id: str) -> list[str]:
    """The turns whose analyses the user hid from the products list, oldest first."""
    hidden = tables.workspace_hidden_analyses
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(hidden.c.turn_id)
            .where(hidden.c.workspace_id == workspace_id)
            .order_by(hidden.c.hidden_at, hidden.c.turn_id)
        )
        return list(result.scalars())


async def hide_analysis(workspace_id: str, turn_id: str) -> None:
    """Leave an analysis out of the products list. Its files stay in the workspace."""
    async with get_db() as conn:
        # An upsert, so hiding twice at once stays idempotent (valid on SQLite and Postgres).
        await conn.execute(
            sa.text(
                "INSERT INTO workspace_hidden_analyses (workspace_id, turn_id, hidden_at) "
                "VALUES (:workspace_id, :turn_id, :now) "
                "ON CONFLICT (workspace_id, turn_id) DO NOTHING"
            ),
            {"workspace_id": workspace_id, "turn_id": turn_id, "now": _now()},
        )


async def unhide_analysis(workspace_id: str, turn_id: str) -> None:
    hidden = tables.workspace_hidden_analyses
    async with get_db() as conn:
        await conn.execute(
            hidden.delete().where(
                hidden.c.workspace_id == workspace_id, hidden.c.turn_id == turn_id
            )
        )


async def turn_file_titles(workspace_id: str, turn_id: str) -> list[str]:
    """Names of the results (not supporting files) a turn added to the workspace."""
    return [
        item["title"]
        for item in await listing(workspace_id)
        if item["turn_id"] == turn_id and not item["supporting"]
    ]


def _item_columns() -> list:
    items = tables.workspace_items
    return [
        items.c.label,
        items.c.added_at,
        items.c.title.label("item_title"),
        items.c.supporting.label("supporting"),
    ]


async def resolve(workspace_id: str, ref: str) -> dict | None:
    """An artifact in this workspace, by label or artifact id, with its ``label``."""
    items, artifacts = tables.workspace_items, tables.artifacts
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(artifacts, *_item_columns())
            .join(items, items.c.artifact_id == artifacts.c.id)
            .where(
                items.c.workspace_id == workspace_id,
                sa.or_(items.c.label == ref, artifacts.c.id == ref),
            )
        )
        rows = _rows(result)
    return ledger.artifact_row(rows[0]) if rows else None


async def list_artifacts(workspace_id: str) -> list[dict]:
    """The workspace's artifacts, each with its ``label`` and ``added_at``, oldest first."""
    items, artifacts = tables.workspace_items, tables.artifacts
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(artifacts, *_item_columns())
            .join(items, items.c.artifact_id == artifacts.c.id)
            .where(items.c.workspace_id == workspace_id)
            .order_by(items.c.added_at)
        )
        return [ledger.artifact_row(row) for row in _rows(result)]


# --- job items ----------------------------------------------------------------


def linked_job_ids_query(workspace_id_param: sa.BindParameter) -> sa.Select:
    """Subquery of job ids linked to a workspace, for scoping job reads."""
    items = tables.workspace_items
    return sa.select(items.c.job_id).where(
        items.c.workspace_id == workspace_id_param, items.c.item_kind == JOB_ITEM
    )


@dataclass(frozen=True)
class _WorkspaceOwner:
    """Who a workspace reads jobs as: its owner, never with admin rights, so what it
    holds does not depend on who happens to be an admin."""

    id: str
    is_admin: bool = False


def _may_hold(job: dict, owner_id: str) -> bool:
    """Whether a workspace owned by ``owner_id`` may hold ``job`` and the files it made."""
    return job_access.can_read(job, _WorkspaceOwner(owner_id))


def _may_delete(job: dict, owner_id: str | None) -> bool:
    """Whether the owner of the workspace holding ``job`` may delete it: their own run,
    not an example everyone shares, which a delete would only hide from them."""
    if owner_id is None or (job.get("visibility") or "private") == "example":
        return False
    return job_access.can_modify(job, _WorkspaceOwner(owner_id))


async def _owner_id(conn, workspace_id: str) -> str | None:
    workspaces = tables.workspaces
    return (
        await conn.execute(sa.select(workspaces.c.user_id).where(workspaces.c.id == workspace_id))
    ).scalar()


async def _require_holdable(conn, workspace_id: str, job_id: str) -> None:
    jobs = tables.jobs
    owner_id = await _owner_id(conn, workspace_id)
    job = (
        (
            await conn.execute(
                sa.select(jobs.c.user_id, jobs.c.visibility).where(jobs.c.id == job_id)
            )
        )
        .mappings()
        .first()
    )
    if owner_id is None or job is None or not _may_hold(dict(job), owner_id):
        raise UnreadableJob("Run not found")


async def link_job(workspace_id: str, job_id: str, *, added_by: str | None = None) -> None:
    """Pull a job into the workspace, and its outputs if it has published.

    ``added_by`` records who added an existing run: a person by hand, or the assistant
    when asked to. A run made in the workspace leaves it unset. A job already here keeps
    what was recorded first. Raises UnreadableJob for a job the owner may not read.
    """
    items = tables.workspace_items
    async with get_db() as conn:
        await _require_holdable(conn, workspace_id, job_id)
        exists = (
            await conn.execute(
                sa.select(items.c.id).where(
                    items.c.workspace_id == workspace_id, items.c.job_id == job_id
                )
            )
        ).first()
        if exists is None:
            await conn.execute(
                items.insert().values(
                    id=str(uuid.uuid4()),
                    workspace_id=workspace_id,
                    item_kind=JOB_ITEM,
                    job_id=job_id,
                    added_at=_now(),
                    added_by=added_by,
                )
            )
    await _add_job_outputs(workspace_id, await ledger.complete_job_step(job_id))


async def unlink_job(workspace_id: str, owner_id: str, job_id: str) -> bool:
    """Take one job, and the files only it brought here, out of this workspace.

    The job itself, its stored outputs and the provenance ledger stay intact, and
    another linked run that produced the same file keeps that file in the workspace.
    """
    items = tables.workspace_items
    async with get_db() as conn:
        unlinked = await conn.execute(
            items.delete().where(
                items.c.workspace_id == workspace_id,
                items.c.item_kind == JOB_ITEM,
                items.c.job_id == job_id,
            )
        )
        if unlinked.rowcount == 0:
            return False
        made = await _files_made_by(conn, job_id)
        kept = await _files_made_by_other_readable_jobs(conn, workspace_id, owner_id, job_id)
        removable = made - kept
        if removable:
            await conn.execute(
                items.delete().where(
                    items.c.workspace_id == workspace_id,
                    items.c.item_kind == ARTIFACT_ITEM,
                    items.c.artifact_id.in_(removable),
                )
            )
        await conn.execute(
            tables.workspaces.update()
            .where(tables.workspaces.c.id == workspace_id)
            .values(updated_at=_now())
        )
    return True


async def added_runs(workspace_id: str) -> dict[str, dict]:
    """job id → when an existing run was added to the workspace and by whom (``user``
    or ``assistant``). A run made in the workspace is not among them."""
    items = tables.workspace_items
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(items.c.job_id, items.c.added_at, items.c.added_by).where(
                items.c.workspace_id == workspace_id,
                items.c.item_kind == JOB_ITEM,
                items.c.added_by.in_((ADDED_BY_USER, ADDED_BY_ASSISTANT)),
            )
        )
        return {
            job_id: {"added_at": added_at, "added_by": added_by}
            for job_id, added_at, added_by in result.fetchall()
        }


async def _add_job_outputs(workspace_id: str, outputs: list[tuple[dict, str]]) -> None:
    if outputs:
        await add_artifacts(
            workspace_id, [(artifact, job_file_label(name)) for artifact, name in outputs]
        )
    else:
        await touch(workspace_id)


async def on_job_published(job_id: str) -> None:
    """Attach a published job's outputs to its step and show them in every linked workspace."""
    outputs = await ledger.complete_job_step(job_id)
    if not outputs:
        return
    items = tables.workspace_items
    async with get_db() as conn:
        workspace_ids = (
            await conn.execute(sa.select(items.c.workspace_id).where(items.c.job_id == job_id))
        ).scalars()
        workspace_ids = list(workspace_ids)
    for workspace_id in workspace_ids:
        await _add_job_outputs(workspace_id, outputs)


# How long an instance may take to record a job's files before another takes over,
# as when the instance stops partway; a recording that failed is tried again sooner.
RECORDING_LEASE_SECONDS = 900.0
RECORDING_RETRY_SECONDS = 60.0


async def _unrecorded_job_ids() -> list[str]:
    """Published jobs whose files have not yet reached the ledger and every workspace
    linking them, as when recording them failed or stopped partway."""
    jobs = tables.jobs
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(jobs.c.id).where(
                jobs.c.status == "complete",
                jobs.c.artifacts_published_at.is_not(None),
                jobs.c.outputs_recorded_at.is_(None),
            )
        )
        return list(result.scalars())


async def _claim_recording(job_id: str) -> bool:
    """Take the lease on recording a job's files; False when another instance holds it."""
    jobs = tables.jobs
    now = datetime.now(UTC)
    stale = (now - timedelta(seconds=RECORDING_LEASE_SECONDS)).isoformat()
    async with get_db() as conn:
        claimed = await conn.execute(
            sa.update(jobs)
            .where(
                jobs.c.id == job_id,
                jobs.c.outputs_recorded_at.is_(None),
                sa.or_(jobs.c.outputs_recording_at.is_(None), jobs.c.outputs_recording_at < stale),
            )
            .values(outputs_recording_at=now.isoformat())
        )
        return claimed.rowcount == 1


async def _retry_recording_soon(job_id: str) -> None:
    """Hand back a lease whose recording failed, so it is taken again after the retry
    wait rather than the whole lease."""
    stale_from = datetime.now(UTC) + timedelta(
        seconds=RECORDING_RETRY_SECONDS - RECORDING_LEASE_SECONDS
    )
    async with get_db() as conn:
        await conn.execute(
            sa.update(tables.jobs)
            .where(tables.jobs.c.id == job_id)
            .values(outputs_recording_at=stale_from.isoformat())
        )


async def _mark_recorded(job_id: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            sa.update(tables.jobs)
            .where(tables.jobs.c.id == job_id)
            .values(outputs_recorded_at=_now())
        )


async def record_published_outputs() -> None:
    """Attach each published job's files to its step and show them in its workspaces.
    One instance records a job at a time; one that fails is tried again later."""
    for job_id in await _unrecorded_job_ids():
        if not await _claim_recording(job_id):
            continue
        try:
            await on_job_published(job_id)
        except Exception:
            logger.exception("Recording the files of job %s failed; it will be tried again", job_id)
            await _retry_recording_soon(job_id)
            continue
        await _mark_recorded(job_id)


async def release_unreadable_job(job: dict) -> None:
    """Take a job, and the files it made, out of every workspace whose owner may no
    longer read it, as when its owner stops sharing it."""
    await _release_job(job["id"], still_held_by=lambda owner_id: _may_hold(job, owner_id))


async def release_deleted_job(job_id: str) -> None:
    """Take a deleted job, and the files it made, out of every workspace: they went with it.
    A file another run also made stays, unless its bytes were stored with this job's
    outputs, which the delete removed."""
    await _release_job(job_id, still_held_by=lambda owner_id: False, bytes_deleted=True)


async def _release_job(
    job_id: str, *, still_held_by: Callable[[str], bool], bytes_deleted: bool = False
) -> None:
    """Drop the job, and the files it made, from each workspace whose owner may no longer
    hold it. A file counts as the job's when the job's step lists it as an output: rows
    are shared per owner by content, so a file can be another job's row as well. It stays
    where another linked job, one the owner may still read, made it too."""
    items, workspaces = tables.workspace_items, tables.workspaces
    async with get_db() as conn:
        made = await _files_made_by(conn, job_id)
        stored_with_job = await _files_stored_with(conn, job_id) if bytes_deleted else set()
        holds_job = sa.or_(items.c.job_id == job_id, items.c.artifact_id.in_(made))
        holders = (
            await conn.execute(
                sa.select(workspaces.c.id, workspaces.c.user_id)
                .join(items, items.c.workspace_id == workspaces.c.id)
                .where(holds_job)
                .distinct()
            )
        ).fetchall()
        for workspace_id, owner_id in holders:
            if still_held_by(owner_id):
                continue
            kept = await _files_made_by_other_readable_jobs(conn, workspace_id, owner_id, job_id)
            kept -= stored_with_job
            await conn.execute(
                items.delete().where(
                    items.c.workspace_id == workspace_id,
                    sa.or_(items.c.job_id == job_id, items.c.artifact_id.in_(made - kept)),
                )
            )


async def _files_stored_with(conn, job_id: str) -> set[str]:
    """Files whose bytes sit in the job's own outputs: rows recorded under the job."""
    artifacts = tables.artifacts
    rows = await conn.execute(sa.select(artifacts.c.id).where(artifacts.c.job_id == job_id))
    return set(rows.scalars())


async def _files_made_by(conn, job_id: str) -> set[str]:
    """Every file the job's steps output, plus the rows recorded under the job itself."""
    steps = tables.provenance_steps
    outputs = (
        await conn.execute(sa.select(steps.c.outputs).where(steps.c.job_id == job_id))
    ).scalars()
    made = {aid for listed in outputs for aid in tables.json_col(listed, [])}
    return made | await _files_stored_with(conn, job_id)


async def _files_made_by_other_readable_jobs(
    conn, workspace_id: str, owner_id: str, job_id: str
) -> set[str]:
    items, jobs = tables.workspace_items, tables.jobs
    linked = (
        await conn.execute(
            sa.select(jobs.c.id, jobs.c.user_id, jobs.c.visibility)
            .join(items, items.c.job_id == jobs.c.id)
            .where(items.c.workspace_id == workspace_id, jobs.c.id != job_id)
        )
    ).mappings()
    kept: set[str] = set()
    for other in [dict(row) for row in linked]:
        if _may_hold(other, owner_id):
            kept |= await _files_made_by(conn, other["id"])
    return kept


def in_workspace(workspace_id: str) -> sa.ColumnElement[bool]:
    """The jobs linked to a workspace, as a ``job_rows`` filter."""
    return tables.jobs.c.id.in_(linked_job_ids_query(sa.literal(workspace_id)))


_JOB_COLUMNS = (
    "id",
    "job_type",
    "status",
    "dataset_id",
    "run_id",
    "config_json",
    "user_id",
    "created_at",
    "started_at",
    "completed_at",
    "error",
)


async def job_rows(
    where: sa.ColumnElement[bool],
    *,
    extra: Sequence[sa.ColumnElement] = (),
    limit: int | None = None,
    oldest_first: bool = False,
) -> list[dict]:
    """Job rows matching ``where``, newest first unless ``oldest_first``, each with its
    stored settings parsed as ``config``; ``extra`` columns are read beside the usual ones."""
    jobs = tables.jobs
    order = jobs.c.created_at.asc() if oldest_first else jobs.c.created_at.desc()
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(*(jobs.c[name] for name in _JOB_COLUMNS), *extra)
            .where(where)
            .order_by(order)
            .limit(limit)
        )
        rows = _rows(result)
    for row in rows:
        row["config"] = tables.json_col(row.pop("config_json"), {})
    return rows


async def list_jobs(workspace_id: str) -> list[dict]:
    async with get_db() as conn:
        owner_id = await _owner_id(conn, workspace_id)
    return await _listed_jobs(in_workspace(workspace_id), owner_id)


async def list_addable_jobs(workspace_id: str, user_id: str) -> list[dict]:
    """The user's own runs that are not in the workspace yet, newest first: at most
    ``ADDABLE_JOBS_LIMIT`` of them, since a picker has no use for more and each run's
    stored settings are read to name it."""
    jobs = tables.jobs
    return await _listed_jobs(
        sa.and_(
            jobs.c.user_id == user_id,
            jobs.c.job_type.in_(RUN_JOB_TYPES),
            jobs.c.id.not_in(linked_job_ids_query(sa.literal(workspace_id))),
        ),
        user_id,
        limit=ADDABLE_JOBS_LIMIT,
    )


async def _listed_jobs(
    where: sa.ColumnElement[bool], owner_id: str | None, limit: int | None = None
) -> list[dict]:
    """Jobs as a workspace owned by ``owner_id`` lists them."""
    rows = await job_rows(where, extra=(tables.jobs.c.visibility,), limit=limit)
    history = await job_history.finished_jobs_of(
        _history_owner(row) for row in rows if _is_waiting(row)
    )
    model_ids = [workspace_display.ModelIds.of(row["config"]) for row in rows]
    names = await data_sources.model_source_names(
        model_id for ids in model_ids for model_id in ids.all()
    )
    return [
        _job_listing(
            row,
            history.get(_history_owner(row), []),
            owner_id,
            workspace_display.job_models(ids, names),
        )
        for row, ids in zip(rows, model_ids, strict=True)
    ]


def _history_owner(job: dict) -> job_history.Owner:
    return (job["user_id"], job["job_type"])


def _is_waiting(job: dict) -> bool:
    return job["status"] in run_summaries.WAITING_STATUSES


def _job_listing(row: dict, history: list[dict], owner_id: str | None, models: list[str]) -> dict:
    """A job as a workspace lists it: what it is, what tells it from its neighbours,
    whether its owner may delete it, and for one still to finish, how long a run like it
    has taken this user before."""
    config = row["config"]
    unlisted = ("config", "user_id", "visibility")
    listed = {key: value for key, value in row.items() if key not in unlisted}
    return {
        **listed,
        "schedule_id": config.get("schedule_id")
        if row["job_type"] == "forecast" and row["user_id"] == owner_id
        else None,
        "deletable": _may_delete(row, owner_id),
        "model_name": workspace_display.job_name(config),
        "models": models,
        "scope": workspace_display.run_scope(config),
        "region_id": config.get("region_id"),
        "blended": row["job_type"] == "forecast" and bool(config.get("blend_id")),
        "area_of_interest": run_summaries.area_of_interest(config),
        "onset_definition": run_summaries.onset_definition(config),
        "expected_seconds": run_summaries.expected_seconds(row, history),
    }


# --- provenance reads ---------------------------------------------------------


def _names(artifacts: dict[str, dict], by_id: dict[str, str]) -> dict[str, str]:
    """The handle shown for each artifact: its label here, else its filename."""
    return {aid: by_id.get(aid, art["filename"]) for aid, art in artifacts.items()}


async def describe(workspace_id: str, artifact: dict, *, verify: bool = False) -> dict:
    shown = await steps_shown_in(workspace_id, {artifact["user_id"]})
    steps, artifacts = await ledger.chain(artifact, shown)
    status = await ledger.verify(steps, artifacts) if verify else {}
    artifacts = {**artifacts, **await _other_outputs(artifact["user_id"], steps, artifacts)}
    names = _names(artifacts, await labels(workspace_id))
    ordered = sorted(steps.values(), key=lambda s: s["created_at"])
    approved_at = await approval_times({s["approval_id"] for s in ordered if s["approval_id"]})
    added = await added_runs(workspace_id)
    return {
        "artifact": {**artifact, "label": names[artifact["id"]]},
        "steps": [
            {
                **presented_step(step),
                "verification": status.get(step["id"]),
                "approved_at": approved_at.get(step["approval_id"]),
                "added_at": added.get(step["job_id"], {}).get("added_at"),
                "added_by": added.get(step["job_id"], {}).get("added_by"),
            }
            for step in ordered
        ],
        "artifacts": [{**art, "label": names[aid]} for aid, art in artifacts.items()],
        "producers": [step["id"] for step in ledger.producers(steps, artifact["id"])],
        "lineage": provenance.render_lineage(artifact, steps, artifacts, names, status),
    }


async def _other_outputs(
    user_id: str, steps: dict[str, dict], known: dict[str, dict]
) -> dict[str, dict]:
    """Files the chain's steps made beside the ones it reads, e.g. the code a run_code step ran."""
    ids = {aid for step in steps.values() for aid in step["outputs"]} - set(known)
    return await ledger.get_artifacts(user_id, ids)


async def approval_times(approval_ids: set[str]) -> dict[str, str]:
    """approval id → when the user approved it, in one read."""
    if not approval_ids:
        return {}
    approvals = tables.approvals
    async with get_db() as conn:
        result = await conn.execute(
            sa.select(approvals.c.id, approvals.c.created_at).where(
                approvals.c.id.in_(approval_ids)
            )
        )
        return dict(result.fetchall())


def presented_step(step: dict) -> dict:
    return {
        **step,
        "description": workspace_display.describe_step(step),
        "display_params": workspace_display.display_params(step["params"]),
    }


def breadcrumb(artifact: dict, steps: dict[str, dict]) -> list[str]:
    """Last few primitives that led to an artifact, oldest first."""
    crumbs: list[str] = []
    step = steps.get(artifact["provenance_step_id"])
    while step is not None and len(crumbs) < 3:
        crumbs.append(step["primitive"])
        step = next((steps[pid] for pid in step["parent_step_ids"] if pid in steps), None)
    return list(reversed(crumbs))


async def listing(workspace_id: str, only: set[str] | None = None) -> list[dict]:
    """Artifacts with breadcrumbs, for the tool result, the prompt and the UI."""
    rows = await list_artifacts(workspace_id)
    if not rows:
        return []
    # A shared run's files are in their owner's ledger, so each owner's steps are read.
    steps = await steps_shown_in(workspace_id, {art["user_id"] for art in rows})
    index = producer_index(steps)
    return [listing_item(art, steps, index) for art in rows if only is None or art["id"] in only]


async def steps_shown_in(workspace_id: str, ledger_owners: set[str]) -> dict[str, dict]:
    """The steps of these users' ledgers that the workspace's owner may see: their own,
    and those of runs they may read. A shared run's file can share bytes with its
    owner's private runs, and those runs' steps stay the owner's."""
    owner_id = await _workspace_owner(workspace_id)
    steps: dict[str, dict] = {}
    for user_id in ledger_owners:
        steps |= await ledger.user_steps(user_id)
    readable = await _readable_jobs(owner_id, {s["job_id"] for s in steps.values() if s["job_id"]})
    return {
        step_id: step
        for step_id, step in steps.items()
        if (step["job_id"] in readable if step["job_id"] else step["user_id"] == owner_id)
    }


async def _workspace_owner(workspace_id: str) -> str | None:
    workspaces = tables.workspaces
    async with get_db() as conn:
        return (
            await conn.execute(
                sa.select(workspaces.c.user_id).where(workspaces.c.id == workspace_id)
            )
        ).scalar()


async def _readable_jobs(owner_id: str | None, job_ids: set[str]) -> set[str]:
    if owner_id is None or not job_ids:
        return set()
    jobs = tables.jobs
    async with get_db() as conn:
        rows = (
            await conn.execute(
                sa.select(jobs.c.id, jobs.c.user_id, jobs.c.visibility).where(
                    jobs.c.id.in_(job_ids)
                )
            )
        ).mappings()
        return {row["id"] for row in rows if _may_hold(dict(row), owner_id)}


def producer_index(steps: dict[str, dict]) -> dict[str, list[dict]]:
    """artifact id → every step that output its bytes."""
    index: dict[str, list[dict]] = {}
    for step in steps.values():
        for artifact_id in step["outputs"]:
            index.setdefault(artifact_id, []).append(step)
    return index


def run_job_ids(artifact_id: str, index: dict[str, list[dict]]) -> list[str]:
    """The jobs an artifact came from: its nearest job steps upstream, oldest first.

    The walk stops at a job step, so a blend's outputs belong to the blend run
    and not also to the benchmark runs the blend read.
    """
    jobs: dict[str, str] = {}
    seen: set[str] = set()
    frontier = [artifact_id]
    while frontier:
        for step in index.get(frontier.pop(), []):
            if step["id"] in seen:
                continue
            seen.add(step["id"])
            if step["job_id"]:
                jobs[step["job_id"]] = step["created_at"]
            else:
                frontier.extend(item["artifact_id"] for item in step["inputs"])
    return sorted(jobs, key=lambda job_id: jobs[job_id])


def listing_item(
    artifact: dict, steps: dict[str, dict], index: dict[str, list[dict]] | None = None
) -> dict:
    step = steps.get(artifact["provenance_step_id"])
    return {
        "id": artifact["id"],
        "label": artifact["label"],
        "title": artifact.get("item_title") or workspace_display.artifact_title(artifact, step),
        "supporting": bool(artifact.get("supporting"))
        or workspace_display.is_training_internal(artifact["filename"]),
        "group": workspace_display.artifact_group(artifact),
        "kind": artifact["kind"],
        "format": artifact["format"],
        "created_at": artifact["added_at"],
        "job_id": step["job_id"] if step else None,
        "step_id": step["id"] if step else None,
        "turn_id": step["turn_id"] if step else None,
        "run_job_ids": run_job_ids(artifact["id"], index or producer_index(steps)),
        "breadcrumb": breadcrumb(artifact, steps),
        "summary": artifact["summary"],
    }


DIGEST_RECENT_ITEMS = 20
DIGEST_RECENT_TURNS = 3


HIDDEN_BY_USER_NOTE = (
    "Items marked (hidden by the user) belong to analyses the user removed from their "
    "results list; do not present them as current results unless the user asks about them."
)


def _digest_line(item: dict, hidden_turns: set[str]) -> str:
    crumbs = " → ".join(item["breadcrumb"]) or "unknown"
    line = f"- {item['label']} — {item['title']} — {item['kind']} — {crumbs}"
    return line + " (hidden by the user)" if item.get("turn_id") in hidden_turns else line


def prompt_listing(
    items: list[dict], referenced: set[str] | None = None, hidden_turns: set[str] | None = None
) -> str:
    """The per-turn artifact digest, capped so the prompt does not grow with the
    workspace (D-R9): counts per group, the most recent items and anything recent
    turns read, then a pointer to ``list_artifacts`` for the rest. Files of analyses
    the user hid stay listed, since later work may build on them, but are marked."""
    if not items:
        return "\n\nThe workspace has no artifacts yet."
    referenced = referenced or set()
    hidden_turns = hidden_turns or set()
    newest = sorted(items, key=lambda item: item["created_at"])[-DIGEST_RECENT_ITEMS:]
    keep = {item["id"] for item in newest} | referenced
    shown = [item for item in items if item["id"] in keep]
    counts = Counter(item["group"] for item in items)
    lines = [
        f"\n\nThis workspace holds {len(items)} artifacts ("
        + ", ".join(f"{group}: {count}" for group, count in sorted(counts.items()))
        + "). The most recent, and those read in the last few turns "
        "(label — title — kind — how it was made):"
    ]
    lines.extend(_digest_line(item, hidden_turns) for item in shown)
    if rest := len(items) - len(shown):
        lines.append(f"- {rest} more — call list_artifacts to see them all.")
    if any(item.get("turn_id") in hidden_turns for item in shown):
        lines.append(HIDDEN_BY_USER_NOTE)
    return "\n".join(lines)


async def recently_read(session_id: str, turns: int = DIGEST_RECENT_TURNS) -> set[str]:
    """Artifact ids the session's last few turns read (their read sets)."""
    async with get_db() as conn:
        rows = await conn.execute(
            sa.text(
                "SELECT read_artifact_ids FROM assistant_turn_logs WHERE session_id = :sid "
                "ORDER BY created_at DESC LIMIT :n"
            ),
            {"sid": session_id, "n": turns},
        )
        return {aid for (ids,) in rows.fetchall() for aid in tables.json_col(ids, [])}


# --- live activity ------------------------------------------------------------


@dataclass(frozen=True)
class Activity:
    """The cheap-to-read state a workspace page watches for changes."""

    job_statuses: dict[str, str]
    artifact_created: dict[str, str]
    follow_up_statuses: dict[str, str] = field(default_factory=dict)
    analysis_titles: dict[str, str] = field(default_factory=dict)
    hidden_analyses: frozenset[str] = frozenset()
    settings_json: str | None = None


async def activity(workspace_id: str) -> Activity:
    jobs, items, follow_ups = tables.jobs, tables.workspace_items, tables.follow_ups
    async with get_db() as conn:
        follow_up_rows = await conn.execute(
            sa.select(follow_ups.c.id, follow_ups.c.status).where(
                follow_ups.c.workspace_id == workspace_id
            )
        )
        follow_up_statuses = dict(follow_up_rows.fetchall())
        job_statuses = await conn.execute(
            sa.select(jobs.c.id, jobs.c.status).where(in_workspace(workspace_id))
        )
        artifact_rows = await conn.execute(
            sa.select(items.c.artifact_id, items.c.added_at).where(
                items.c.workspace_id == workspace_id, items.c.item_kind == ARTIFACT_ITEM
            )
        )
        analysis_rows = await conn.execute(
            sa.select(tables.workspace_analyses.c.turn_id, tables.workspace_analyses.c.title).where(
                tables.workspace_analyses.c.workspace_id == workspace_id
            )
        )
        hidden_rows = await conn.execute(
            sa.select(tables.workspace_hidden_analyses.c.turn_id).where(
                tables.workspace_hidden_analyses.c.workspace_id == workspace_id
            )
        )
        settings_json = await conn.scalar(
            sa.select(tables.workspaces.c.settings_json).where(
                tables.workspaces.c.id == workspace_id
            )
        )
        return Activity(
            dict(job_statuses.fetchall()),
            dict(artifact_rows.fetchall()),
            follow_up_statuses,
            dict(analysis_rows.fetchall()),
            frozenset(hidden_rows.scalars()),
            settings_json,
        )


def artifacts_since(current: Activity, since: str | None) -> set[str]:
    """Artifacts a client holding everything up to ``since`` may not have seen.

    Inclusive, since timestamps can tie; the client merges by id.
    """
    return {
        artifact_id
        for artifact_id, added_at in current.artifact_created.items()
        if since is None or added_at >= since
    }


@dataclass(frozen=True)
class ActivityChanges:
    """What moved between two activity snapshots: each is an event the page is sent."""

    jobs: bool
    new_artifacts: set[str]
    follow_ups: bool
    analyses: bool
    settings: bool = False

    @property
    def any(self) -> bool:
        return (
            self.jobs
            or bool(self.new_artifacts)
            or self.follow_ups
            or self.analyses
            or self.settings
        )


def activity_changes(previous: Activity, current: Activity) -> ActivityChanges:
    return ActivityChanges(
        jobs=previous.job_statuses != current.job_statuses,
        new_artifacts=set(current.artifact_created) - set(previous.artifact_created),
        follow_ups=previous.follow_up_statuses != current.follow_up_statuses,
        settings=previous.settings_json != current.settings_json,
        analyses=previous.analysis_titles != current.analysis_titles
        or previous.hidden_analyses != current.hidden_analyses,
    )


# --- session promotion --------------------------------------------------------


async def promote_session(session_id: str, user_id: str) -> dict:
    """Create a workspace from an existing session, linking its jobs and re-scoping it."""
    async with get_db() as conn:
        row = (
            (
                await conn.execute(
                    sa.text(
                        "SELECT id, title, scope FROM chat_sessions WHERE id = :id AND user_id = :uid"
                    ),
                    {"id": session_id, "uid": user_id},
                )
            )
            .mappings()
            .fetchone()
        )
    if row is None:
        raise WorkspaceError("Session not found")
    scope = tables.json_col(row["scope"], {})
    if scope.get("kind") == WORKSPACE_KIND:
        return await require_workspace(scope["key"], user_id)
    workspace = await create_workspace(user_id, row["title"] or scope.get("title") or "Workspace")
    for job_id in scope.get("job_ids") or []:
        with contextlib.suppress(UnreadableJob):
            await link_job(workspace["id"], job_id)
    new_scope = {
        "kind": WORKSPACE_KIND,
        "key": workspace["id"],
        "title": workspace["name"],
        "job_ids": [],
    }
    async with get_db() as conn:
        await conn.execute(
            sa.text("UPDATE chat_sessions SET scope = :scope, updated_at = :now WHERE id = :id"),
            {"scope": json.dumps(new_scope), "now": _now(), "id": session_id},
        )
    return workspace
