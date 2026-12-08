"""Live forecast jobs.

A forecast is a `job_type='forecast'` job that runs a completed blend's
models forward against live GFS conditions and scores them against the
blend's trained weights. Status, logs, and output artifacts (the blended
probability output) are served by the shared `/jobs/{id}`
endpoints; this router only handles submission, listing, and the model
registry.
"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Response, status

from ai_almanac.server.auth import (
    AdminUser,
    CurrentUser,
    OptionalCurrentUser,
    require_forecasting,
)
from ai_almanac.server.db import get_db
from ai_almanac.server.services import (
    forecast_checks,
    forecast_schedules,
    job_access,
    trajectory_sets,
)
from ai_almanac.server.services.forecast_models import (
    load_forecast_model_registry,
    load_init_sources,
)
from ai_almanac.server.services.job_submission import (
    ForecastCreate,
    ForecastOut,
    ForecastRefreshOut,
    create_forecast_for_user,
    forecast_row_to_out,
)
from ai_almanac.server.services.ledger import Attribution
from ai_almanac.server.tables import jobs

# The whole router is gated on the forecasting feature flag (on by default).
# User endpoints still require an authenticated user (CurrentUser); the
# trajectory-generation view stays admin-only (AdminUser).
router = APIRouter(
    prefix="/forecasts", tags=["forecasts"], dependencies=[Depends(require_forecasting)]
)


@router.post("", response_model=ForecastOut, status_code=status.HTTP_201_CREATED)
async def create_forecast(body: ForecastCreate, user: CurrentUser):
    return await create_forecast_for_user(body, user.id, attribution=Attribution.by_user(user.id))


@router.post("/check", response_model=forecast_checks.ForecastCheckOut)
async def check_forecast(body: ForecastCreate, user: CurrentUser):
    """What a forecast would plan and cost, or why it can't run. Submits nothing."""
    return await forecast_checks.check_forecast(body, user.id)


@router.post(
    "/{forecast_id}/refresh",
    response_model=ForecastRefreshOut,
    status_code=status.HTTP_201_CREATED,
)
async def refresh_forecast(
    forecast_id: str, user: CurrentUser, response: Response, force: bool = False
):
    """Re-run a forecast with its original spec so it reuses the cached season.
    An up-to-date forecast starts no run and answers 200 with itself, unless
    `force` asks for a run anyway."""
    refreshed = await forecast_schedules.update_forecast(
        forecast_id, user.id, force=force, attribution=Attribution.by_user(user.id)
    )
    if refreshed.up_to_date:
        response.status_code = status.HTTP_200_OK
    return refreshed


@router.get("/trajectories")
async def list_trajectory_sets(_admin: AdminUser):
    """Trajectory-set coverage for the admin generation view."""
    async with get_db() as conn:
        return await trajectory_sets.list_sets(conn)


@router.get("", response_model=list[ForecastOut])
async def list_forecasts(user: OptionalCurrentUser):
    async with get_db() as conn:
        rows = (
            (
                await conn.execute(
                    sa.select(jobs)
                    .where(
                        job_access.listing_filter(user.id if user else None),
                        jobs.c.job_type == "forecast",
                    )
                    .order_by(jobs.c.created_at.desc())
                )
            )
            .mappings()
            .fetchall()
        )
    return [forecast_row_to_out(dict(r), user.id if user else "") for r in rows]


@router.get("/models")
async def list_forecast_models():
    return await load_forecast_model_registry()


@router.get("/init-sources")
async def list_init_sources():
    return load_init_sources()
