"""Config endpoints — metric defs, ROMP defaults, runtime SPA config."""

from __future__ import annotations

import json

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

from ai_almanac.server.auth import CurrentUser, can_schedule_forecasts
from ai_almanac.server.routers.feedback import feedback_enabled
from ai_almanac.server.services import guardrails
from ai_almanac.settings import get_metric_definitions, get_romp_defaults, settings

router = APIRouter(prefix="/config", tags=["config"])


def _app_version() -> str:
    """Package version, suffixed with a build SHA when the build provides one
    (`ALMANAC_BUILD_SHA`), so feedback reports can pinpoint the exact build."""
    import os

    from ai_almanac import __version__

    sha = os.environ.get("ALMANAC_BUILD_SHA", "").strip()
    return f"{__version__}+{sha[:12]}" if sha else __version__


@router.get("/metrics")
def list_metrics() -> list[dict]:
    return get_metric_definitions()


@router.get("/romp-defaults")
def romp_defaults() -> dict:
    return get_romp_defaults()


class GuardrailThresholds(BaseModel):
    """The thresholds the platform enforces, read-only.

    Shown to admins editing assistant prose, so they see what its {{placeholders}}
    resolve to, and read by forms so they prefill values the server will accept.
    Editing them is a platform setting (PATCH /settings), because the submission
    chokepoint reads the same value.
    """

    min_onset_years: int
    min_training_years: int
    blend_member_warn: int
    small_sample_years: int
    presatellite_end_year: int


@router.get("/guardrails", response_model=GuardrailThresholds)
async def guardrail_thresholds(user: CurrentUser) -> GuardrailThresholds:
    return GuardrailThresholds(**vars(guardrails.current()))


@router.get("/capabilities")
async def capabilities(user: CurrentUser) -> dict[str, bool]:
    from ai_almanac.server.services.llm import llm_is_configured
    from ai_almanac.server.services.llm_profiles import chat_available_for_user

    if settings.deployment_mode == "shared":
        chat = await chat_available_for_user(user.id)
    else:
        chat = llm_is_configured()
    # Whether new blends train the day-level blend, so the blend form offers its settings.
    return {
        "chat": chat,
        "day_level_blend": settings.enable_day_level_blend,
        "forecast_scheduling": can_schedule_forecasts(user),
    }


# Mounted at the root path (not under /config/) so the SPA's `<script
# src="/config.js">` tag in `app.html` resolves without prefix juggling.
root_router = APIRouter(tags=["config"])


@root_router.get("/config.js", include_in_schema=False)
def runtime_spa_config() -> Response:
    """Runtime config the SvelteKit SPA reads at boot.

    Exposed as JS so it loads synchronously before the app bundle. A `JSON.parse`
    payload would technically be valid but a global assignment is the simplest
    contract for the frontend.
    """
    from ai_almanac.server.services.setup import setup_required

    payload = {
        "apiUrl": "",  # same-origin by default
        "authMode": settings.auth_mode,
        "submittedByEnabled": bool(settings.submitted_by_header),
        "submittedByHeader": settings.submitted_by_header,
        "version": _app_version(),
        "feedbackEnabled": feedback_enabled(),
        "setupRequired": setup_required(),
    }
    body = f"window.__ALMANAC_CONFIG__ = {json.dumps(payload)};\n"
    return Response(
        content=body,
        media_type="application/javascript",
        headers={"Cache-Control": "no-store"},
    )
