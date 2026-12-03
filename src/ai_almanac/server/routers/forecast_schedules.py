"""API endpoints for automatic forecast schedules and internal scheduler ticks."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from ai_almanac.server.auth import (
    AuthenticatedUser,
    require_admin,
    require_forecast_scheduling,
    require_user,
)
from ai_almanac.server.services import forecast_schedules as service
from ai_almanac.server.services.forecast_schedules import (
    RunNowOut,
    RunNowRequest,
    ScheduleCreateRequest,
    ScheduleDetailOut,
    ScheduleOut,
    SchedulePreviewOut,
    SchedulePreviewRequest,
    SchedulerTickOut,
    ScheduleUpdateRequest,
)
from ai_almanac.settings import settings

SchedulingUser = Annotated[AuthenticatedUser, Depends(require_forecast_scheduling)]

router = APIRouter(
    prefix="/forecast-schedules",
    tags=["forecast-schedules"],
)


@router.post("/preview", response_model=SchedulePreviewOut)
async def preview_forecast_schedule(
    body: SchedulePreviewRequest,
    user: SchedulingUser,
) -> SchedulePreviewOut:
    return await service.preview_schedule(body, user)


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_forecast_schedule(
    body: ScheduleCreateRequest,
    user: SchedulingUser,
) -> ScheduleOut:
    return await service.create_schedule(body, user)


@router.get("", response_model=list[ScheduleOut])
async def list_forecast_schedules(
    user: SchedulingUser,
    workspace_id: str | None = None,
) -> list[ScheduleOut]:
    return await service.list_schedules(user, workspace_id=workspace_id)


@router.get("/{schedule_id}", response_model=ScheduleDetailOut)
async def get_forecast_schedule(
    schedule_id: str,
    user: SchedulingUser,
) -> ScheduleDetailOut:
    return await service.get_schedule(schedule_id, user)


@router.patch("/{schedule_id}", response_model=ScheduleOut)
async def update_forecast_schedule(
    schedule_id: str,
    body: ScheduleUpdateRequest,
    user: SchedulingUser,
) -> ScheduleOut:
    return await service.update_schedule(schedule_id, body, user)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_forecast_schedule(
    schedule_id: str,
    user: SchedulingUser,
) -> Response:
    await service.delete_schedule(schedule_id, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{schedule_id}/run-now", response_model=RunNowOut, status_code=status.HTTP_201_CREATED
)
async def run_forecast_schedule_now(
    schedule_id: str,
    user: SchedulingUser,
    body: RunNowRequest | None = None,
) -> RunNowOut:
    return await service.run_schedule_now(
        schedule_id,
        user,
        force=body.force if body is not None else False,
    )


async def _require_scheduler_tick_auth(request: Request) -> None:
    """Allow either the configured bearer token (for Cloud Scheduler) or an admin user."""
    expected = settings.scheduler_tick_token.strip()
    if expected:
        auth_header = request.headers.get("authorization") or ""
        scheme, _, token = auth_header.partition(" ")
        if (
            scheme.lower() == "bearer"
            and token.strip()
            and hmac.compare_digest(token.strip().encode(), expected.encode())
        ):
            return
    user = await require_user(request)
    await require_admin(user)


internal_router = APIRouter(
    prefix="/internal/scheduler",
    tags=["internal"],
    dependencies=[Depends(_require_scheduler_tick_auth)],
)


@internal_router.post("/tick", response_model=SchedulerTickOut)
async def trigger_scheduler_tick() -> SchedulerTickOut:
    return await service.run_scheduler_tick()
