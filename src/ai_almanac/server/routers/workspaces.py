"""Workspaces router.

POST /workspaces                                   create
GET  /workspaces                                   list mine
GET  /workspaces/{id}                              detail: settings, jobs + artifacts
DELETE /workspaces/{id}                            delete workspace, keep jobs + ledger
GET  /workspaces/{id}/summary                      season state, setup, latest forecast, headline skill
GET  /workspaces/{id}/runs/{run}/skill-by-area     a benchmark run's skill per area, model, window
GET  /workspaces/{id}/settings                     the workspace's defaults, e.g. its season
GET  /workspaces/{id}/settings/effective           the same, unset ones filled with platform defaults
PATCH /workspaces/{id}/settings                    change named settings; null clears one
PATCH /workspaces/{id}/artifacts/{aid}             rename a file; null restores its default name
PATCH /workspaces/{id}/analyses/{turn_id}          rename an analysis; null clears its name
PUT  /workspaces/{id}/analyses/{turn_id}/hidden    hide an analysis from the products list
DELETE /workspaces/{id}/analyses/{turn_id}/hidden  show it again
POST /workspaces/{id}/jobs                         link a job
DELETE /workspaces/{id}/jobs/{job_id}              unlink a job from this workspace
GET  /workspaces/{id}/addable-jobs                 the user's runs not in the workspace yet
GET  /workspaces/{id}/artifacts                    artifacts with breadcrumbs
GET  /workspaces/{id}/artifacts/{aid}/download     the file
GET  /workspaces/{id}/artifacts/{aid}/provenance   chain; ?verify=true re-hashes
POST /workspaces/promote                           workspace from an existing session
DELETE /workspaces/{id}/follow-ups/{fid}          cancel a queued follow-up
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ai_almanac.server.auth import CurrentUser, require_workspaces

from ..services import (
    boundaries,
    follow_ups,
    ledger,
    skill_area_summaries,
    skill_by_area,
    workspace_settings,
    workspace_summary,
    workspaces,
)
from ..services.boundaries import AreaLevel
from ..services.focus_area import FocusArea, FocusUnits, area_label
from ..services.run_summaries import OnsetDefinition
from ..services.seasons import SeasonPhase, resolve_season
from ..services.skill_area_summaries import SkillByArea
from ..services.workspace_settings import ShownSettings, WorkspaceSettings, shown
from ..services.workspace_summary import JobHeadline, WorkspaceSummary

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces", tags=["workspaces"], dependencies=[Depends(require_workspaces)]
)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    settings: WorkspaceSettings | None = None


class WorkspaceOut(BaseModel):
    id: str
    name: str
    description: str
    created_at: str
    updated_at: str
    # Still under the name a blank workspace is made with, so not yet named by its owner.
    untitled: bool


class WorkspaceListItem(WorkspaceOut):
    """A workspace row in the directory/switcher, enriched with operational triage fields."""

    study_area: str | None = None
    season_badge: str | None = None
    season_phase: SeasonPhase | None = None
    run_count: int = 0
    failed_run_count: int = 0


class WorkspaceDescriptionIn(BaseModel):
    """A new name or description for a workspace; a field left out keeps its value."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class Span(BaseModel):
    start: int
    end: int


class RunScope(BaseModel):
    """What tells a run from its neighbours; each part is null when its settings do not say."""

    place: str | None
    years: Span | None
    lead_days: Span | None


class WorkspaceJobOut(BaseModel):
    id: str
    schedule_id: str | None = None
    job_type: str
    status: str
    dataset_id: str
    run_id: str | None
    model_name: str | None
    # The models a run uses, by the names their archives were registered under;
    # empty for a job that names its one model in model_name.
    models: list[str]
    scope: RunScope
    created_at: str
    started_at: str | None
    completed_at: str | None
    error: str | None
    # The workspace's owner may delete it: their own run, not a shared example.
    deletable: bool
    region_id: str | None
    blended: bool  # a forecast scored with a blend's weights, so it has an onset map
    # The areas the run was limited to, by name (or one lat/lon box in words); null
    # when it covered its whole region.
    area_of_interest: list[str] | None
    onset_definition: OnsetDefinition | None  # null for a job that uses none
    # For a job still to finish: how long a run like it has taken this user, start to
    # finish; null without such a past run.
    expected_seconds: int | None
    # What the result row leads with; a benchmark run's headline sits on its best model's job.
    headline: JobHeadline | None = None


class ArtifactOut(BaseModel):
    id: str
    label: str
    title: str
    group: str
    kind: str
    format: str
    created_at: str
    job_id: str | None
    step_id: str | None
    turn_id: str | None
    run_job_ids: list[str]  # nearest upstream jobs, oldest first; groups the file under their runs
    breadcrumb: list[str]
    summary: dict[str, Any]
    supporting: bool  # a file a result was made from, not a result itself


class AnalysisOut(BaseModel):
    """The name of the files one chat turn made."""

    turn_id: str
    title: str
    named_by: Literal["assistant", "user"]


class WorkspaceDetail(WorkspaceOut):
    settings: ShownSettings
    jobs: list[WorkspaceJobOut]
    artifacts: list[ArtifactOut]
    analyses: list[AnalysisOut]
    hidden_analyses: list[str] = Field(
        description="Turn ids of the analyses the user hid from the products list"
    )


class RenameIn(BaseModel):
    title: str | None = Field(description="The new name; null goes back to the default")


class FollowUpOut(BaseModel):
    id: str
    session_id: str
    job_ids: list[str]
    instruction: str
    status: str
    created_at: str


class LinkJobIn(BaseModel):
    job_id: str
    # "added": an existing run picked by hand. "started": a run just started from the
    # workspace, which the record of how it was made already attributes.
    origin: Literal["added", "started"] = "added"


class PromoteIn(BaseModel):
    session_id: str


class ProvenanceStepOut(BaseModel):
    id: str
    created_at: str
    completed_at: str | None
    actor_kind: str
    primitive: str
    primitive_version: str
    description: str
    params: dict[str, Any]
    display_params: dict[str, Any]
    inputs: list[dict[str, Any]]
    outputs: list[str]
    runtime: dict[str, Any]
    job_id: str | None
    code_hash: str | None
    turn_id: str | None
    session_id: str | None
    ruleset_id: str | None
    ruleset_version: int | None
    model_name: str | None
    approval_id: str | None
    approved_at: str | None
    # When this step's run, made elsewhere, was added to the workspace, and whether a
    # person picked it or the assistant added it; both null when the run was made here.
    added_at: str | None = None
    added_by: Literal["user", "assistant"] | None = None
    parent_step_ids: list[str]
    step_hash: str
    verification: str | None


class ProvenanceArtifactOut(BaseModel):
    id: str
    label: str
    filename: str
    kind: str
    format: str
    content_hash: str
    provenance_step_id: str


class ProvenanceOut(BaseModel):
    artifact: ProvenanceArtifactOut
    steps: list[ProvenanceStepOut]
    artifacts: list[ProvenanceArtifactOut]
    producers: list[str]  # every step that output this artifact's bytes, oldest first
    lineage: str


_SEASON_PHASE_LABELS: dict[SeasonPhase, str] = {
    "in_season": "In season",
    "upcoming": "Upcoming",
    "ended": "Ended",
}


def _format_study_area(area: FocusArea, country_names: Mapping[str, str]) -> str:
    if not isinstance(area, FocusUnits):
        return area_label(area)
    if area.level == "adm0":
        return area_label(area)
    country = country_names.get(area.iso, area.iso) if area.iso else None
    unit_summary = area.units[0] if len(area.units) == 1 else f"{len(area.units)} areas"
    return f"{country} · {unit_summary}" if country else unit_summary


def _triage_fields(
    row: dict,
    today: date,
    counts: tuple[int, int],
    country_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    try:
        settings = workspace_settings.parse_settings(row.get("settings_json"))
    except (ValueError, TypeError, AttributeError) as exc:
        logger.warning(
            "Ignoring unreadable settings_json for workspace %s: %s",
            row.get("id"),
            type(exc).__name__,
        )
        settings = WorkspaceSettings()
    names = boundaries.known_country_names() if country_names is None else country_names
    study_area = (
        _format_study_area(settings.study_area, names) if settings.study_area is not None else None
    )
    season_badge: str | None = None
    season_phase: SeasonPhase | None = None
    if settings.season is not None:
        state = resolve_season(settings.season, today, settings.season_year)
        season_phase = state.phase
        season_badge = f"{state.label} · {_SEASON_PHASE_LABELS[state.phase]}"
    run_count, failed_run_count = counts
    return {
        "study_area": study_area,
        "season_badge": season_badge,
        "season_phase": season_phase,
        "run_count": run_count,
        "failed_run_count": failed_run_count,
    }


def _out(row: dict) -> WorkspaceOut:
    return WorkspaceOut(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        untitled=row["name"] == workspaces.UNTITLED_NAME,
    )


def _list_item(row: dict, triage: Mapping[str, Any]) -> WorkspaceListItem:
    return WorkspaceListItem(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        untitled=row["name"] == workspaces.UNTITLED_NAME,
        **triage,
    )


async def _job_outs(workspace_id: str) -> list[WorkspaceJobOut]:
    """The workspace's jobs with the headline each result row leads with."""
    jobs, headlines = await asyncio.gather(
        workspaces.list_jobs(workspace_id), workspace_summary.job_headlines(workspace_id)
    )
    return [WorkspaceJobOut(**job, headline=headlines.get(job["id"])) for job in jobs]


async def owned_workspace(workspace_id: str, user: CurrentUser) -> dict:
    """The caller's own workspace; anyone else's is not found."""
    try:
        return await workspaces.require_workspace(workspace_id, user.id)
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


OwnedWorkspace = Annotated[dict, Depends(owned_workspace)]


@router.post("", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(body: WorkspaceIn, user: CurrentUser):
    try:
        made = await workspaces.create_workspace(
            user.id, body.name, body.description, body.settings
        )
        return _out(made)
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/blank", response_model=WorkspaceOut)
async def start_blank_workspace(user: CurrentUser):
    """A workspace with nothing in it yet, made only when the user has no untouched one."""
    return _out(await workspaces.blank_workspace(user.id))


@router.get("", response_model=list[WorkspaceListItem])
async def list_workspaces(user: CurrentUser):
    rows = await workspaces.list_workspaces(user.id)
    counts = await workspaces.workspace_run_counts([row["id"] for row in rows])
    today = date.today()
    country_names = await boundaries.cached_country_names()
    return [
        _list_item(row, _triage_fields(row, today, counts.get(row["id"], (0, 0)), country_names))
        for row in rows
    ]


@router.post("/promote", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def promote_session(body: PromoteIn, user: CurrentUser):
    try:
        return _out(await workspaces.promote_session(body.session_id, user.id))
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{workspace_id}", response_model=WorkspaceDetail)
async def get_workspace(workspace: OwnedWorkspace):
    workspace_id = workspace["id"]
    return WorkspaceDetail(
        **_out(workspace).model_dump(),
        settings=shown(workspace_settings.parse_settings(workspace["settings_json"])),
        jobs=await _job_outs(workspace_id),
        artifacts=[ArtifactOut(**item) for item in await workspaces.listing(workspace_id)],
        analyses=[AnalysisOut(**row) for row in await workspaces.list_analyses(workspace_id)],
        hidden_analyses=await workspaces.hidden_analyses(workspace_id),
    )


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
async def describe_workspace(workspace: OwnedWorkspace, body: WorkspaceDescriptionIn):
    try:
        described = await workspaces.describe_workspace(
            workspace["id"], name=body.name, description=body.description
        )
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _out(described)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(workspace: OwnedWorkspace) -> None:
    await workspaces.delete_workspace(workspace["id"], workspace["user_id"])


@router.get("/{workspace_id}/summary", response_model=WorkspaceSummary)
async def get_workspace_summary(workspace: OwnedWorkspace):
    """The facts above a workspace's results: season state, setup, latest forecast, skill."""
    workspace_id = workspace["id"]
    return await workspace_summary.summarize(workspace_id)


@router.get("/{workspace_id}/runs/{run_id}/skill-by-area", response_model=SkillByArea)
async def get_run_skill_by_area(
    workspace: OwnedWorkspace,
    run_id: str,
    level: Annotated[AreaLevel | None, Query()] = None,
    within: Annotated[str | None, Query(max_length=120)] = None,
    areas: Annotated[list[str] | None, Query()] = None,
):
    """A benchmark run's skill per area, model and lead window. With no query the areas
    are the run's own area of interest; ``level`` asks for another administrative
    level, ``within`` for the areas inside one larger area, ``areas`` for named ones."""
    workspace_id = workspace["id"]
    try:
        return await skill_by_area.summarize_skill_by_area(
            workspace_id, run_id, level=level, within=within, areas=areas
        )
    except skill_by_area.RunNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except skill_area_summaries.SkillByAreaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except boundaries.BoundaryUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except skill_area_summaries.SkillMapsUnreadable as exc:
        raise HTTPException(
            status_code=500, detail=skill_area_summaries.SKILL_MAPS_UNREADABLE
        ) from exc


@router.patch("/{workspace_id}/artifacts/{artifact_id}", response_model=ArtifactOut)
async def rename_artifact(workspace: OwnedWorkspace, artifact_id: str, body: RenameIn):
    workspace_id = workspace["id"]
    try:
        renamed = await workspaces.rename_artifact(workspace_id, artifact_id, body.title)
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not renamed:
        raise HTTPException(status_code=404, detail="File not found in this workspace")
    [item] = await workspaces.listing(workspace_id, only={artifact_id})
    return ArtifactOut(**item)


@router.patch("/{workspace_id}/analyses/{turn_id}", response_model=AnalysisOut | None)
async def rename_analysis(workspace: OwnedWorkspace, turn_id: str, body: RenameIn):
    """Name an analysis; null clears the name, so it shows the question again."""
    workspace_id = workspace["id"]
    # Clearing always works, so a name whose files have since gone can still be removed.
    if body.title is not None and not await workspaces.turn_file_titles(workspace_id, turn_id):
        raise HTTPException(
            status_code=404, detail="No analysis in this workspace came from that turn"
        )
    try:
        named = await workspaces.name_analysis(workspace_id, turn_id, body.title, "user")
    except workspaces.WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AnalysisOut(**named) if named else None


@router.put("/{workspace_id}/analyses/{turn_id}/hidden", status_code=204)
async def hide_analysis(workspace: OwnedWorkspace, turn_id: str) -> None:
    """Leave an analysis out of the products list; its files stay in the workspace."""
    workspace_id = workspace["id"]
    if not await workspaces.turn_file_titles(workspace_id, turn_id):
        raise HTTPException(
            status_code=404, detail="No analysis in this workspace came from that turn"
        )
    await workspaces.hide_analysis(workspace_id, turn_id)


@router.delete("/{workspace_id}/analyses/{turn_id}/hidden", status_code=204)
async def unhide_analysis(workspace: OwnedWorkspace, turn_id: str) -> None:
    """Show a hidden analysis in the products list again."""
    await workspaces.unhide_analysis(workspace["id"], turn_id)


@router.get("/{workspace_id}/settings", response_model=ShownSettings)
async def get_settings(workspace: OwnedWorkspace):
    workspace_id = workspace["id"]
    return shown(await workspace_settings.get_settings(workspace_id))


@router.get("/{workspace_id}/settings/effective", response_model=ShownSettings)
async def get_effective_settings(workspace: OwnedWorkspace):
    """What a run here uses today: the settings with platform defaults for unset ones."""
    workspace_id = workspace["id"]
    return shown(workspace_settings.effective(await workspace_settings.get_settings(workspace_id)))


# The body is taken raw so a bad write is answered in plain words, not FastAPI's
# error list; the schema is still published for clients.
_SETTINGS_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/WorkspaceSettings"}}
        },
    }
}


@router.patch(
    "/{workspace_id}/settings", response_model=ShownSettings, openapi_extra=_SETTINGS_BODY
)
async def update_settings(
    workspace: OwnedWorkspace, body: Annotated[dict[str, Any], Body()]
) -> ShownSettings:
    workspace_id = workspace["id"]
    try:
        patch = workspace_settings.parse_patch(body)
    except workspace_settings.InvalidWorkspaceSettings as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return shown(await workspace_settings.update_settings(workspace_id, patch))


EVENTS_POLL_SECONDS = 3.0
# Closes before Cloud Run's default 300 s request timeout; the client reconnects.
EVENTS_LIFETIME_SECONDS = 240.0


def _sse(event_type: str, **payload: Sequence[BaseModel | str] | BaseModel) -> str:
    """Send the same representations as the REST routes."""
    from fastapi.encoders import jsonable_encoder

    return f"data: {json.dumps(jsonable_encoder({'type': event_type, **payload}))}\n\n"


def _settings_event(snapshot: workspaces.Activity) -> str:
    return _sse(
        "settings", settings=shown(workspace_settings.parse_settings(snapshot.settings_json))
    )


async def _jobs_event(workspace_id: str) -> str:
    return _sse("jobs", jobs=await _job_outs(workspace_id))


async def _artifacts_event(workspace_id: str, ids: set[str]) -> str:
    items = await workspaces.listing(workspace_id, only=ids)
    return _sse("artifacts", artifacts=[ArtifactOut(**item) for item in items])


async def _analyses_event(workspace_id: str) -> str:
    rows = await workspaces.list_analyses(workspace_id)
    return _sse(
        "analyses",
        analyses=[AnalysisOut(**row) for row in rows],
        hidden_analyses=await workspaces.hidden_analyses(workspace_id),
    )


async def _follow_ups_event(workspace_id: str) -> str:
    items = await follow_ups.list_for_workspace(workspace_id)
    return _sse("follow_ups", follow_ups=[FollowUpOut(**item) for item in items])


async def _activity_events(
    workspace_id: str, since: str | None, request: Request
) -> AsyncIterator[str]:
    """Job lists, follow-ups and new artifacts, sent only when the cheap snapshot changes.

    ponytail: polls the database per open stream, since job status is written
    by the supervisor/Modal outside this process; a LISTEN/NOTIFY or pub/sub
    feed can replace the loop if many pages watch at once.
    """
    previous = await workspaces.activity(workspace_id)
    yield await _jobs_event(workspace_id)
    yield await _follow_ups_event(workspace_id)
    yield _settings_event(previous)
    if unseen := workspaces.artifacts_since(previous, since):
        yield await _artifacts_event(workspace_id, unseen)
    deadline = time.monotonic() + EVENTS_LIFETIME_SECONDS
    while time.monotonic() < deadline and not await request.is_disconnected():
        await asyncio.sleep(EVENTS_POLL_SECONDS)
        current = await workspaces.activity(workspace_id)
        changes = workspaces.activity_changes(previous, current)
        if changes.jobs:
            yield await _jobs_event(workspace_id)
        if changes.new_artifacts:
            yield await _artifacts_event(workspace_id, changes.new_artifacts)
        if changes.follow_ups:
            yield await _follow_ups_event(workspace_id)
        if changes.analyses:
            yield await _analyses_event(workspace_id)
        if changes.settings:
            yield _settings_event(current)
        if not changes.any:
            yield ": keep-alive\n\n"
        previous = current


@router.get("/{workspace_id}/events")
async def workspace_events(
    workspace: OwnedWorkspace,
    request: Request,
    since: str | None = Query(default=None, description="Newest artifact created_at held"),
):
    workspace_id = workspace["id"]
    return StreamingResponse(
        _activity_events(workspace_id, since, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{workspace_id}/jobs", response_model=list[WorkspaceJobOut])
async def link_job(workspace: OwnedWorkspace, body: LinkJobIn):
    workspace_id = workspace["id"]
    added_by = workspaces.ADDED_BY_USER if body.origin == "added" else None
    try:
        await workspaces.link_job(workspace_id, body.job_id, added_by=added_by)
    except workspaces.UnreadableJob as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return await _job_outs(workspace_id)


@router.delete("/{workspace_id}/jobs/{job_id}", response_model=list[WorkspaceJobOut])
async def unlink_job(workspace: OwnedWorkspace, job_id: str):
    workspace_id = workspace["id"]
    if not await workspaces.unlink_job(workspace_id, workspace["user_id"], job_id):
        raise HTTPException(status_code=404, detail="Run not found in this workspace")
    return await _job_outs(workspace_id)


@router.get("/{workspace_id}/addable-jobs", response_model=list[WorkspaceJobOut])
async def list_addable_jobs(workspace: OwnedWorkspace, user: CurrentUser):
    """The user's own benchmarks, blends and forecasts that are not in the workspace."""
    workspace_id = workspace["id"]
    jobs = await workspaces.list_addable_jobs(workspace_id, user.id)
    return [WorkspaceJobOut(**job) for job in jobs]


@router.get("/{workspace_id}/artifacts", response_model=list[ArtifactOut])
async def list_artifacts(workspace: OwnedWorkspace):
    workspace_id = workspace["id"]
    return [ArtifactOut(**item) for item in await workspaces.listing(workspace_id)]


async def _artifact(workspace: dict, artifact_id: str) -> dict:
    artifact = await workspaces.resolve(workspace["id"], artifact_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return artifact


@router.get("/{workspace_id}/artifacts/{artifact_id}/download")
async def download_artifact(workspace: OwnedWorkspace, artifact_id: str):
    """The file as stored, with its provenance chain stamped into this copy."""
    artifact = await _artifact(workspace, artifact_id)
    shown = await workspaces.steps_shown_in(workspace["id"], {artifact["user_id"]})
    steps, _ = await ledger.chain(artifact, shown)
    scratch = Path(tempfile.mkdtemp(prefix="download-"))
    copy = await asyncio.to_thread(ledger.stamped_copy, artifact, ledger.history(steps), scratch)
    if copy is None:
        shutil.rmtree(scratch, ignore_errors=True)
        raise HTTPException(status_code=404, detail="Artifact file is missing from storage")
    return FileResponse(
        copy,
        filename=f"{artifact['label']}{copy.suffix}",
        background=BackgroundTask(shutil.rmtree, scratch, ignore_errors=True),
    )


@router.get("/{workspace_id}/artifacts/{artifact_id}/provenance", response_model=ProvenanceOut)
async def artifact_provenance(
    workspace: OwnedWorkspace,
    artifact_id: str,
    verify: bool = Query(default=False),
):
    artifact = await _artifact(workspace, artifact_id)
    described = await workspaces.describe(workspace["id"], artifact, verify=verify)
    return ProvenanceOut(
        artifact=ProvenanceArtifactOut(**described["artifact"]),
        steps=[
            ProvenanceStepOut(
                **(
                    step
                    if step["user_id"] == workspace["user_id"]
                    else {**step, "session_id": None}
                )
            )
            for step in described["steps"]
        ],
        artifacts=[ProvenanceArtifactOut(**row) for row in described["artifacts"]],
        producers=described["producers"],
        lineage=described["lineage"],
    )


@router.delete("/{workspace_id}/follow-ups/{follow_up_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_follow_up(workspace: OwnedWorkspace, follow_up_id: str, user: CurrentUser) -> None:
    workspace_id = workspace["id"]
    if not await follow_ups.cancel(workspace_id, follow_up_id, user.id):
        raise HTTPException(status_code=404, detail="No queued follow-up to cancel")
