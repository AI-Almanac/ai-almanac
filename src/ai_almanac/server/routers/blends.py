"""Blend training jobs.

A blend is a `job_type='blend'` job that trains forecast blending weights.
Status, logs, and the weight artifacts are served by the shared
`/jobs/{id}` endpoints; this router only handles submission and listing in the
user's "blends" mental model.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, status

from ai_almanac.server.auth import CurrentUser, OptionalCurrentUser
from ai_almanac.server.db import get_db
from ai_almanac.server.services import data_sources as data_source_service
from ai_almanac.server.services import job_access
from ai_almanac.server.services.job_submission import (
    BlendCreate,
    BlendOut,
    blend_row_to_out,
    create_blend_for_user,
)
from ai_almanac.server.services.ledger import Attribution
from ai_almanac.server.tables import jobs

router = APIRouter(prefix="/blends", tags=["blends"])


@router.post("", response_model=BlendOut, status_code=status.HTTP_201_CREATED)
async def create_blend(body: BlendCreate, user: CurrentUser):
    return await create_blend_for_user(body, user.id, attribution=Attribution.by_user(user.id))


@router.get("/{blend_id}", response_model=BlendOut)
async def get_blend(blend_id: str, user: OptionalCurrentUser):
    row = await job_access.fetch_job(blend_id)
    if not row or row["job_type"] != "blend" or not job_access.can_read(row, user):
        raise HTTPException(status_code=404, detail="Blend not found")
    ids = json.loads(row.get("config_json") or "{}").get("model_source_ids") or []
    members = await data_source_service.list_sources(kind="model", source_ids=ids)
    return blend_row_to_out(row, user.id if user else "", {s["id"]: s for s in members})


@router.get("", response_model=list[BlendOut])
async def list_blends(user: OptionalCurrentUser):
    async with get_db() as conn:
        rows = (
            (
                await conn.execute(
                    sa.select(jobs)
                    .where(
                        job_access.listing_filter(user.id if user else None),
                        jobs.c.job_type == "blend",
                    )
                    .order_by(jobs.c.created_at.desc())
                )
            )
            .mappings()
            .fetchall()
        )
    # Unscoped on purpose: an example blend's members may be its curator's
    # private sources, and viewers need their live-model links to forecast from
    # it. Like create_forecast_for_user, sharing a blend shares its members'
    # technical parameters; only public registry ids reach the response.
    sources_by_id = {s["id"]: s for s in await data_source_service.list_sources(kind="model")}
    return [blend_row_to_out(dict(r), user.id if user else "", sources_by_id) for r in rows]
