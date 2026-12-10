"""Starting a workspace afresh, and naming it once there is something to name."""

from __future__ import annotations

import json
from uuid import uuid4

import sqlalchemy as sa

from ai_almanac.server.db import get_db
from tests.helpers.workspaces import conversation_in


async def _blank(client, headers) -> dict:
    response = await client.post("/workspaces/blank", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _say_something(session_id: str) -> None:
    turn = [{"role": "user", "content": "How did the models do?"}]
    async with get_db() as conn:
        await conn.execute(
            sa.text("UPDATE chat_sessions SET transcript = :t WHERE id = :id"),
            {"t": json.dumps(turn), "id": session_id},
        )


async def test_blank_workspace_is_reused_until_used_for_chat_or_settings(
    client, as_new_user
) -> None:
    first = await _blank(client, as_new_user)
    session_id = await conversation_in(client, as_new_user, first["id"])
    reused = await _blank(client, as_new_user)
    listed = (await client.get("/workspaces", headers=as_new_user)).json()

    assert reused["id"] == first["id"]
    assert first["untitled"] is True
    assert [ws["id"] for ws in listed] == [first["id"]]

    await _say_something(session_id)
    after_chat = await _blank(client, as_new_user)
    assert after_chat["id"] != first["id"]

    area = {"lat_min": 8.0, "lat_max": 12.0, "lon_min": 36.0, "lon_max": 40.0}
    patched = await client.patch(
        f"/workspaces/{after_chat['id']}/settings", headers=as_new_user, json={"study_area": area}
    )
    assert patched.status_code == 200, patched.text

    after_settings = await _blank(client, as_new_user)
    assert after_settings["id"] != after_chat["id"]


async def test_naming_a_workspace_keeps_its_description_and_ends_its_untitled_state(
    client, as_new_user
) -> None:
    ws = await _blank(client, as_new_user)
    url = f"/workspaces/{ws['id']}"
    await client.patch(url, headers=as_new_user, json={"description": "Kiremt onset skill"})

    blank_name = await client.patch(url, headers=as_new_user, json={"name": "   "})
    assert blank_name.status_code == 422
    assert blank_name.json()["detail"] == "Workspace name is required"

    renamed = await client.patch(url, headers=as_new_user, json={"name": "  Ethiopia 2026 "})
    fresh = await _blank(client, as_new_user)

    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert (body["name"], body["description"], body["untitled"]) == (
        "Ethiopia 2026",
        "Kiremt onset skill",
        False,
    )
    assert fresh["id"] != ws["id"], "a named workspace is no longer blank"


async def test_another_users_workspace_is_not_reused_or_renamed(client, as_new_user) -> None:
    theirs = await _blank(client, {"X-Forwarded-User": f"pytest-{uuid4()}"})

    mine = await _blank(client, as_new_user)
    rename = await client.patch(
        f"/workspaces/{theirs['id']}", headers=as_new_user, json={"name": "Mine now"}
    )

    assert mine["id"] != theirs["id"]
    assert rename.status_code == 404
