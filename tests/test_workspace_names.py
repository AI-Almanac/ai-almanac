"""What a workspace calls its results: file names, analysis names, and hiding analyses."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pydantic_ai.models.test import TestModel

from ai_almanac.server.services import analysis_names, ledger, workspaces
from ai_almanac.server.services.turn_log import TurnRecord
from tests.helpers.files import write_nc, write_png
from tests.helpers.sse import sse_events
from tests.helpers.workspaces import workspace_with_session


async def _made_by_turn(
    user_id: str, wid: str, session_id: str, turn_id: str, files: list[ledger.OutputFile]
) -> list[dict]:
    turn = TurnRecord(session_id=session_id, user_id=user_id, scope_kind="workspace")
    turn.turn_id = turn_id
    _, artifacts = await ledger.write_step(
        ledger.StepDraft(primitive="figure.test", version="1.0.0", params={}),
        ledger.Attribution.by_assistant(user_id, session_id, approved=False, turn=turn),
        files,
    )
    await workspaces.add_artifacts(
        wid,
        [
            (a, workspaces.NewItem(f.label, f.title, f.supporting))
            for a, f in zip(artifacts, files, strict=True)
        ],
    )
    return artifacts


@pytest.mark.asyncio
async def test_a_file_keeps_the_name_it_was_given_until_the_user_renames_it(
    client, as_new_user, user_id, tmp_path: Path
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    [figure] = await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-1",
        [
            ledger.OutputFile(
                path=write_png(tmp_path / "x_p_within_14d.png"),
                label="x_p_within_14d",
                title="Onset within 14 days, by state",
            )
        ],
    )
    base = f"/workspaces/{wid}/artifacts/{figure['id']}"

    [named] = await workspaces.listing(wid)
    renamed = await client.patch(base, headers=as_new_user, json={"title": "  Kiremt   onset map "})
    empty = await client.patch(base, headers=as_new_user, json={"title": "   "})
    restored = await client.patch(base, headers=as_new_user, json={"title": None})
    missing = await client.patch(
        f"/workspaces/{wid}/artifacts/nope", headers=as_new_user, json={"title": "x"}
    )

    assert named["title"] == "Onset within 14 days, by state"
    assert renamed.json()["title"] == "Kiremt onset map"
    assert renamed.json()["label"] == "x_p_within_14d", "the assistant's handle never changes"
    assert empty.status_code == 400
    assert restored.json()["title"] == "X p within 14d"
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_the_assistant_names_a_turns_results_but_never_over_the_users_name(
    client, as_new_user, user_id, tmp_path: Path
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-1",
        [ledger.OutputFile(path=write_png(tmp_path / "map.png"), label="map")],
    )
    model = TestModel(custom_output_text='"Amhara zones: FuXi onset, July 2024."')

    named = await analysis_names.name_turn(wid, "turn-1", "Which zones see onset?", model)
    renamed = await client.patch(
        f"/workspaces/{wid}/analyses/turn-1", headers=as_new_user, json={"title": "My Amhara map"}
    )
    again = await analysis_names.name_turn(wid, "turn-1", "Which zones see onset?", model)
    nothing_made = await analysis_names.name_turn(wid, "turn-2", "Hello?", model)
    detail = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
    cleared = await client.patch(
        f"/workspaces/{wid}/analyses/turn-1", headers=as_new_user, json={"title": None}
    )
    missing = await client.patch(
        f"/workspaces/{wid}/analyses/{'x' * 5000}", headers=as_new_user, json={"title": "Not here"}
    )
    await workspaces.name_analysis(wid, "turn-gone", "Old map", "assistant")
    cleared_orphan = await client.patch(
        f"/workspaces/{wid}/analyses/turn-gone", headers=as_new_user, json={"title": None}
    )

    assert named == {
        "turn_id": "turn-1",
        "title": "Amhara zones: FuXi onset, July 2024",
        "named_by": "assistant",
    }
    assert renamed.json()["named_by"] == "user"
    assert again is None and nothing_made is None
    assert detail["analyses"] == [
        {"turn_id": "turn-1", "title": "My Amhara map", "named_by": "user"}
    ]
    assert cleared.json() is None
    assert missing.status_code == 404
    assert cleared_orphan.status_code == 200, cleared_orphan.text
    assert await workspaces.list_analyses(wid) == []


@pytest.mark.asyncio
async def test_analysis_name_and_hide_changes_reach_an_open_workspace_page(
    client, as_new_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.routers import workspaces as workspaces_router

    monkeypatch.setattr(workspaces_router, "EVENTS_POLL_SECONDS", 0.01)
    monkeypatch.setattr(workspaces_router, "EVENTS_LIFETIME_SECONDS", 0.3)
    workspace, _ = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]

    async def update_while_the_page_is_open() -> None:
        await asyncio.sleep(0.1)
        await workspaces.name_analysis(wid, "turn-1", "Amhara onset", "assistant")
        await workspaces.hide_analysis(wid, "turn-1")

    updating = asyncio.create_task(update_while_the_page_is_open())
    async with client.stream("GET", f"/workspaces/{wid}/events", headers=as_new_user) as response:
        body = "".join([chunk async for chunk in response.aiter_text()])
    await asyncio.gather(updating)

    events = [e for e in sse_events(body) if e["type"] == "analyses"]
    assert events
    assert events[-1]["analyses"] == [
        {"turn_id": "turn-1", "title": "Amhara onset", "named_by": "assistant"}
    ]
    assert events[-1]["hidden_analyses"] == ["turn-1"]


@pytest.mark.asyncio
async def test_an_analysis_is_named_by_what_the_assistant_called_its_result_not_the_question(
    client, as_new_user, user_id, tmp_path: Path
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-1",
        [
            ledger.OutputFile(
                path=write_png(tmp_path / "fuxi_rain.png"),
                label="fuxi_rain",
                title="FuXi rainfall over Ethiopia, June 2024",
            ),
            ledger.OutputFile(
                path=write_nc(tmp_path / "outlines.nc"),
                label="outlines",
                title="Ethiopia area outlines",
                supporting=True,
            ),
        ],
    )
    await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-2",
        [ledger.OutputFile(path=write_nc(tmp_path / "rain.nc", seed=2.0), label="rain")],
    )
    question = "Show me the raw rainfall over ethiopia from fuxi for june 2024"
    asked = TestModel(custom_output_text="Ethiopia: FuXi rainfall")

    titled = await analysis_names.name_turn(wid, "turn-1", question, None)
    untitled_without_a_model = await analysis_names.name_turn(wid, "turn-2", question, None)
    untitled = await analysis_names.name_turn(wid, "turn-2", question, asked)

    assert titled == {
        "turn_id": "turn-1",
        "title": "FuXi rainfall over Ethiopia, June 2024",
        "named_by": "assistant",
    }
    assert untitled_without_a_model is None
    assert untitled is not None and untitled["title"] == "Ethiopia: FuXi rainfall"


@pytest.mark.asyncio
async def test_a_hidden_analysis_leaves_the_list_but_keeps_its_files_until_shown_again(
    client, as_new_user, user_id, tmp_path: Path
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-wrong",
        [ledger.OutputFile(path=write_png(tmp_path / "map.png"), label="map")],
    )
    hidden_url = f"/workspaces/{wid}/analyses/turn-wrong/hidden"

    missing = await client.put(
        f"/workspaces/{wid}/analyses/turn-nowhere/hidden", headers=as_new_user
    )
    hidden = await client.put(hidden_url, headers=as_new_user)
    again = await client.put(hidden_url, headers=as_new_user)
    while_hidden = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
    shown = await client.delete(hidden_url, headers=as_new_user)
    after = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()

    assert missing.status_code == 404
    assert (hidden.status_code, again.status_code, shown.status_code) == (204, 204, 204)
    assert while_hidden["hidden_analyses"] == ["turn-wrong"]
    assert [a["label"] for a in while_hidden["artifacts"]] == ["map"], "hiding deletes nothing"
    assert after["hidden_analyses"] == []


@pytest.mark.asyncio
async def test_nobody_else_can_hide_or_show_an_analysis_in_my_workspace(
    client, as_new_user, user_id, tmp_path: Path
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    await _made_by_turn(
        user_id,
        wid,
        session["id"],
        "turn-1",
        [ledger.OutputFile(path=write_png(tmp_path / "map.png"), label="map")],
    )
    await workspaces.hide_analysis(wid, "turn-1")
    stranger = {"X-Forwarded-User": "pytest-stranger"}
    hidden_url = f"/workspaces/{wid}/analyses/turn-1/hidden"

    put = await client.put(hidden_url, headers=stranger)
    delete = await client.delete(hidden_url, headers=stranger)

    assert (put.status_code, delete.status_code) == (404, 404)
    assert await workspaces.hidden_analyses(wid) == ["turn-1"]
