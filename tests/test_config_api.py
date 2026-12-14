from __future__ import annotations

import httpx
import pytest


def _spa_is_built() -> bool:
    from ai_almanac.server.app import _STATIC_READY

    return _STATIC_READY


@pytest.mark.skipif(
    not _spa_is_built(),
    reason=(
        "no built SPA bundle; run `pixi run build-web` first. The static mount is "
        "resolved at import time, so this cannot be faked with a fixture. CI builds "
        "the frontend before pytest, so coverage is preserved there."
    ),
)
@pytest.mark.asyncio
async def test_spa_entrypoint_is_not_cached(client: httpx.AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
