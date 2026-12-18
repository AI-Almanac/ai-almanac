"""A workspace holds another user's run only while that user shares it."""

from __future__ import annotations

import sqlite3
from uuid import uuid4

import pytest

from ai_almanac.paths import database_path
from ai_almanac.server.services import ledger, turn_log, workspaces
from tests.helpers.records import BENCHMARK_CONFIG, insert_job, sign_in
from tests.helpers.workspaces import conversation_in, workspace_with_session, write_job_outputs


async def _signed_in() -> tuple[dict[str, str], str]:
    headers = {"X-Forwarded-User": f"pytest-{uuid4()}"}
    return headers, await sign_in(headers)


async def _publish(job_id: str) -> list[dict]:
    with sqlite3.connect(database_path()) as conn:
        conn.execute("UPDATE jobs SET status = 'complete' WHERE id = ?", (job_id,))
        conn.commit()
    write_job_outputs(job_id, 1.0)
    await workspaces.on_job_published(job_id)
    return [artifact for artifact, _ in await ledger.complete_job_step(job_id)]


@pytest.mark.parametrize("published_before_unsharing", [False, True])
@pytest.mark.asyncio
async def test_an_unshared_run_leaves_the_workspaces_it_was_shared_into(
    client, published_before_unsharing: bool
) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    job_id = insert_job(owner_id, BENCHMARK_CONFIG, status="running", visibility="shared")
    workspace = await workspaces.create_workspace(reader_id, "Senegal 2026")
    wid = workspace["id"]
    linked = await client.post(f"/workspaces/{wid}/jobs", headers=reader, json={"job_id": job_id})
    assert linked.status_code == 200, linked.text

    published = await _publish(job_id) if published_before_unsharing else []
    unshared = await client.post(f"/jobs/{job_id}/unshare", headers=owner)
    assert unshared.status_code == 200, unshared.text
    published = published or await _publish(job_id)
    assert published

    detail = (await client.get(f"/workspaces/{wid}", headers=reader)).json()
    assert detail["jobs"] == [] and detail["artifacts"] == []
    for artifact in published:
        base = f"/workspaces/{wid}/artifacts/{artifact['id']}"
        assert (await client.get(f"{base}/download", headers=reader)).status_code == 404
        assert (await client.get(f"{base}/provenance", headers=reader)).status_code == 404


@pytest.mark.asyncio
async def test_unsharing_keeps_the_run_in_its_owners_workspace(client) -> None:
    owner, owner_id = await _signed_in()
    job_id = insert_job(owner_id, BENCHMARK_CONFIG, visibility="shared")
    write_job_outputs(job_id, 1.0)
    workspace = await workspaces.create_workspace(owner_id, "Senegal 2026")
    await workspaces.link_job(workspace["id"], job_id)

    await client.post(f"/jobs/{job_id}/unshare", headers=owner)

    detail = (await client.get(f"/workspaces/{workspace['id']}", headers=owner)).json()
    assert [job["id"] for job in detail["jobs"]] == [job_id]
    assert {artifact["job_id"] for artifact in detail["artifacts"]} == {job_id}


@pytest.mark.asyncio
async def test_a_conversation_promoted_to_a_workspace_brings_only_runs_still_shared(
    client,
) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    theirs = insert_job(owner_id, BENCHMARK_CONFIG, visibility="shared")
    mine = insert_job(reader_id, BENCHMARK_CONFIG)
    scope = {"kind": "benchmark_run_group", "key": "run-1", "job_ids": [theirs, mine]}
    session = await client.post(
        "/chat/sessions", headers=reader, json={"title": "Their run", "scope": scope}
    )
    assert session.status_code == 201, session.text
    await client.post(f"/jobs/{theirs}/unshare", headers=owner)

    promoted = await client.post(
        "/workspaces/promote", headers=reader, json={"session_id": session.json()["id"]}
    )

    assert promoted.status_code == 201, promoted.text
    detail = (await client.get(f"/workspaces/{promoted.json()['id']}", headers=reader)).json()
    assert [job["id"] for job in detail["jobs"]] == [mine]


async def _link(client, headers: dict[str, str], wid: str, job_id: str) -> None:
    linked = await client.post(f"/workspaces/{wid}/jobs", headers=headers, json={"job_id": job_id})
    assert linked.status_code == 200, linked.text


@pytest.mark.asyncio
async def test_unsharing_a_rerun_takes_back_files_its_owners_private_run_made_first(
    client,
) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    private = insert_job(owner_id, BENCHMARK_CONFIG, status="running")
    await _publish(private)
    rerun = insert_job(owner_id, BENCHMARK_CONFIG, status="running", visibility="shared")
    same_bytes = await _publish(rerun)
    assert {artifact["job_id"] for artifact in same_bytes} == {private}
    workspace = await workspaces.create_workspace(reader_id, "Senegal 2026")
    wid = workspace["id"]
    await _link(client, reader, wid, rerun)

    await client.post(f"/jobs/{rerun}/unshare", headers=owner)

    detail = (await client.get(f"/workspaces/{wid}", headers=reader)).json()
    assert detail["jobs"] == [] and detail["artifacts"] == []
    for artifact in same_bytes:
        download = f"/workspaces/{wid}/artifacts/{artifact['id']}/download"
        assert (await client.get(download, headers=reader)).status_code == 404


@pytest.mark.asyncio
async def test_show_in_chat_only_finds_the_owners_conversation_in_its_workspace(client) -> None:
    owner, owner_id = await _signed_in()
    reader, _ = await _signed_in()
    workspace, session = await workspace_with_session(client, owner)
    other = await workspaces.create_workspace(owner_id, "Other")
    await conversation_in(client, owner, workspace["id"])
    await workspace_with_session(client, reader)
    turn_id = str(uuid4())
    await turn_log.record_turn(
        turn_log.TurnRecord(session_id=session["id"], user_id=owner_id, turn_id=turn_id)
    )

    async def matches(headers, **filters):
        response = await client.get(
            "/chat/sessions", headers=headers, params={"turn_id": turn_id, **filters}
        )
        assert response.status_code == 200
        return [row["id"] for row in response.json()]

    assert await matches(owner, scope_kind="workspace", scope_key=workspace["id"]) == [
        session["id"]
    ]
    assert await matches(owner, scope_kind="workspace", scope_key=other["id"]) == []
    assert await matches(reader) == []


@pytest.mark.asyncio
async def test_a_shared_runs_record_keeps_its_assistant_conversation_private(client) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    workspace, session = await workspace_with_session(client, owner)
    shared_in = await workspaces.create_workspace(reader_id, "Shared results")
    job_id = insert_job(owner_id, BENCHMARK_CONFIG, status="running", visibility="shared")
    turn_id = str(uuid4())
    actor = ledger.Attribution(
        owner_id, "assistant", approved=True, session_id=session["id"], turn_id=turn_id
    )
    await ledger.open_job_step(job_id, "benchmark", BENCHMARK_CONFIG, actor)
    await _link(client, owner, workspace["id"], job_id)
    await _link(client, reader, shared_in["id"], job_id)
    [artifact, *_] = await _publish(job_id)

    for headers, wid, expected in [
        (owner, workspace["id"], session["id"]),
        (reader, shared_in["id"], None),
    ]:
        response = await client.get(
            f"/workspaces/{wid}/artifacts/{artifact['id']}/provenance", headers=headers
        )
        assert response.status_code == 200, response.text
        [step] = response.json()["steps"]
        assert step["session_id"] == expected
        assert step["job_id"] == job_id
        matches = await client.get("/chat/sessions", headers=headers, params={"turn_id": turn_id})
        assert matches.status_code == 200
        assert [row["id"] for row in matches.json()] == ([expected] if expected else [])


@pytest.mark.asyncio
async def test_a_shared_runs_history_leaves_out_its_owners_private_runs(client) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    private = insert_job(owner_id, BENCHMARK_CONFIG, status="running")
    await _publish(private)
    shared = insert_job(owner_id, BENCHMARK_CONFIG, status="running", visibility="shared")
    [artifact, *_] = await _publish(shared)
    workspace = await workspaces.create_workspace(reader_id, "Senegal 2026")
    await _link(client, reader, workspace["id"], shared)

    provenance = await client.get(
        f"/workspaces/{workspace['id']}/artifacts/{artifact['id']}/provenance", headers=reader
    )

    assert provenance.status_code == 200, provenance.text
    assert {step["job_id"] for step in provenance.json()["steps"]} == {shared}


@pytest.mark.asyncio
async def test_a_shared_run_is_listed_under_its_run_beside_the_readers_own(client) -> None:
    owner, owner_id = await _signed_in()
    reader, reader_id = await _signed_in()
    own = insert_job(reader_id, BENCHMARK_CONFIG, status="running")
    shared = insert_job(owner_id, BENCHMARK_CONFIG, status="running", visibility="shared")
    workspace = await workspaces.create_workspace(reader_id, "Senegal 2026")
    await _link(client, reader, workspace["id"], own)
    await _publish(own)
    await _link(client, reader, workspace["id"], shared)
    await _publish(shared)

    listed = await workspaces.listing(workspace["id"])

    assert {item["job_id"] for item in listed} == {own, shared}


@pytest.mark.asyncio
async def test_a_deleted_run_leaves_its_workspace_with_its_files(client) -> None:
    owner, owner_id = await _signed_in()
    job_id = insert_job(owner_id, BENCHMARK_CONFIG, status="running")
    workspace = await workspaces.create_workspace(owner_id, "Senegal 2026")
    await _link(client, owner, workspace["id"], job_id)
    await _publish(job_id)

    deleted = await client.delete(f"/jobs/{job_id}", headers=owner)

    assert deleted.status_code == 204, deleted.text
    detail = (await client.get(f"/workspaces/{workspace['id']}", headers=owner)).json()
    assert detail["jobs"] == [] and detail["artifacts"] == []


@pytest.mark.asyncio
async def test_deleting_the_run_a_files_bytes_are_stored_with_drops_it_even_if_a_rerun_made_it(
    client,
) -> None:
    owner, owner_id = await _signed_in()
    first = insert_job(owner_id, BENCHMARK_CONFIG, status="running")
    rerun = insert_job(owner_id, BENCHMARK_CONFIG, status="running")
    workspace = await workspaces.create_workspace(owner_id, "Senegal 2026")
    await _link(client, owner, workspace["id"], first)
    await _link(client, owner, workspace["id"], rerun)
    await _publish(first)
    same_bytes = await _publish(rerun)
    assert {artifact["job_id"] for artifact in same_bytes} == {first}

    deleted = await client.delete(f"/jobs/{first}", headers=owner)

    assert deleted.status_code == 204, deleted.text
    detail = (await client.get(f"/workspaces/{workspace['id']}", headers=owner)).json()
    assert [job["id"] for job in detail["jobs"]] == [rerun]
    assert detail["artifacts"] == []
