"""Runs in a workspace: linking one shows its files once however many runs made them,
the event stream reports what changed, and runs can be added by hand."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_almanac.server.services import (
    ledger,
    workspaces,
)
from tests.helpers.records import BENCHMARK_CONFIG, insert_job
from tests.helpers.sse import sse_events
from tests.helpers.workspaces import (
    job_step_in_record,
    workspace_with_session,
    write_job_outputs,
)


@pytest.mark.asyncio
async def test_linked_jobs_get_semantic_labels_and_share_identical_outputs(
    client, as_new_user, user_id
) -> None:
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    job_ids = []
    for seed in (1.0, 2.0):
        job_id = insert_job(user_id, BENCHMARK_CONFIG)
        write_job_outputs(job_id, seed)
        await workspaces.link_job(wid, job_id)
        job_ids.append(job_id)

    body = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
    by_label = {a["label"]: a for a in body["artifacts"]}
    assert sorted(by_label) == [
        "climatology_onset_doy_1998-2024",
        "spatial_metrics_aifs_1-15",
        "spatial_metrics_aifs_1-15_2",
    ]
    climatology = by_label["climatology_onset_doy_1998-2024"]
    assert climatology["title"] == "Climatology · onset day of year · 1998–2024"
    assert climatology["job_id"] == job_ids[0]
    assert by_label["spatial_metrics_aifs_1-15_2"]["job_id"] == job_ids[1]
    assert [job["scope"] for job in body["jobs"]] == 2 * [
        {
            "place": "Ethiopia",
            "years": {"start": 1998, "end": 2024},
            "lead_days": {"start": 1, "end": 30},
        }
    ]

    steps = await ledger.user_steps(user_id)
    assert all(climatology["id"] in step["outputs"] for step in steps.values())
    assert len(steps) == 2

    other = (await workspaces.create_workspace(user_id, "Second look"))["id"]
    await workspaces.link_job(other, job_ids[0])
    assert len(await ledger.user_steps(user_id)) == 2, "a job has one step in every workspace"
    assert "climatology_onset_doy_1998-2024" in (await workspaces.labels(other)).values()

    response = await client.get(
        f"/workspaces/{wid}/artifacts/{climatology['id']}/provenance", headers=as_new_user
    )
    body = response.json()
    assert len(body["producers"]) == 2, "both runs produced these bytes"
    step = body["steps"][0]
    assert step["description"].startswith("Benchmark run of AIFS against CHIRPS Ethiopia")
    assert "obs_dir" in step["params"] and "obs_dir" not in step["display_params"]


@pytest.mark.asyncio
async def test_workspace_events_send_jobs_then_only_unseen_artifacts(
    client, as_new_user, user_id, monkeypatch
) -> None:
    import json

    from ai_almanac.server.routers import workspaces as workspaces_router

    # The initial batch and the reconnect cursor need no polling cycle.
    monkeypatch.setattr(workspaces_router, "EVENTS_LIFETIME_SECONDS", 0.0)
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    job_id = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(job_id, 1.0)
    await workspaces.link_job(wid, job_id)

    async def events(since: str | None = None) -> list[dict]:
        params = {"since": since} if since else {}
        async with client.stream(
            "GET", f"/workspaces/{wid}/events", headers=as_new_user, params=params
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "".join([chunk async for chunk in response.aiter_text()])
        return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]

    other_user = {"X-Forwarded-User": "another-reader"}
    denied = await client.get(f"/workspaces/{wid}/events", headers=other_user)
    assert denied.status_code == 404

    first = await events()
    types = [event["type"] for event in first]
    assert types.index("jobs") < types.index("artifacts")
    jobs, artifacts = (
        next(e for e in first if e["type"] == kind) for kind in ("jobs", "artifacts")
    )
    assert [job["id"] for job in jobs["jobs"]] == [job_id]
    newest = max(artifact["created_at"] for artifact in artifacts["artifacts"])
    assert len(artifacts["artifacts"]) == 2

    resumed = await events(since=newest)
    resent = {
        a["id"] for event in resumed if event["type"] == "artifacts" for a in event["artifacts"]
    }
    assert resent == {a["id"] for a in artifacts["artifacts"] if a["created_at"] == newest}


@pytest.mark.asyncio
async def test_workspace_events_carry_a_forecasts_issue_dates(
    client, as_new_user, user_id, monkeypatch
) -> None:
    from ai_almanac.server.routers import workspaces as workspaces_router
    from ai_almanac.server.services.storage import get_storage

    monkeypatch.setattr(workspaces_router, "EVENTS_LIFETIME_SECONDS", 0.0)
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    blend_id = insert_job(user_id, {"blend_name": "Kiremt blend"}, job_type="blend")
    forecast_id = insert_job(user_id, {"blend_id": blend_id}, job_type="forecast")
    output, _ = get_storage().job_output_uri(forecast_id)
    (Path(output) / "blended_forecast_probabilities.csv").write_text(
        "id,time,cv_week1,cv_week2,cv_week3,cv_week4,cv_later,lat,lon\n"
        "a,2026-05-04,0.1,0.1,0.1,0.1,0.6,9.0,38.0\n"
        "a,2026-07-01,0.6,0.2,0.1,0.05,0.05,9.0,38.0\n"
    )
    await workspaces.link_job(wid, forecast_id)

    async with client.stream("GET", f"/workspaces/{wid}/events", headers=as_new_user) as response:
        body = "".join([chunk async for chunk in response.aiter_text()])

    [jobs] = [event for event in sse_events(body) if event["type"] == "jobs"]
    [forecast] = jobs["jobs"]
    assert forecast["headline"]["first_issue_date"] == "2026-05-04"
    assert forecast["headline"]["last_issue_date"] == "2026-07-01"


@pytest.mark.asyncio
async def test_the_record_says_when_an_existing_run_was_added_by_hand(
    client, as_new_user, user_id
) -> None:
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    picked = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(picked, 1.0)
    started = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(started, 2.0)

    added = await client.post(
        f"/workspaces/{wid}/jobs", headers=as_new_user, json={"job_id": picked}
    )
    await client.post(
        f"/workspaces/{wid}/jobs",
        headers=as_new_user,
        json={"job_id": started, "origin": "started"},
    )

    assert added.status_code == 200, added.text
    by_hand = await job_step_in_record(client, as_new_user, wid, picked)
    made_here = await job_step_in_record(client, as_new_user, wid, started)
    assert by_hand["added_at"] is not None and by_hand["added_by"] == "user"
    assert (made_here["added_at"], made_here["added_by"]) == (None, None)


@pytest.mark.asyncio
async def test_the_runs_offered_for_adding_stop_at_the_most_recent_few(
    client, as_new_user, user_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    monkeypatch.setattr(workspaces, "ADDABLE_JOBS_LIMIT", 2)
    for _ in range(3):
        insert_job(user_id, BENCHMARK_CONFIG)

    offered = await client.get(f"/workspaces/{workspace['id']}/addable-jobs", headers=as_new_user)

    assert len(offered.json()) == 2
    assert all("config" not in job and "config_json" not in job for job in offered.json())


@pytest.mark.asyncio
async def test_the_runs_offered_for_adding_are_the_users_own_that_are_not_here_yet(
    client, as_new_user, user_id
) -> None:
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    already_here = insert_job(user_id, BENCHMARK_CONFIG)
    await workspaces.link_job(wid, already_here)
    not_here = insert_job(user_id, BENCHMARK_CONFIG, job_type="blend")
    insert_job("someone-else", BENCHMARK_CONFIG)

    offered = await client.get(f"/workspaces/{wid}/addable-jobs", headers=as_new_user)

    assert offered.status_code == 200, offered.text
    assert [(job["id"], job["job_type"]) for job in offered.json()] == [(not_here, "blend")]

    await client.post(f"/workspaces/{wid}/jobs", headers=as_new_user, json={"job_id": not_here})
    after = await client.get(f"/workspaces/{wid}/addable-jobs", headers=as_new_user)
    assert after.json() == []


@pytest.mark.asyncio
async def test_only_the_owners_own_runs_are_offered_for_deleting(
    client, as_new_user, user_id
) -> None:
    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    own = insert_job(user_id, BENCHMARK_CONFIG, status="failed")
    shared = insert_job("someone-else", BENCHMARK_CONFIG, visibility="shared")
    own_example = insert_job(user_id, BENCHMARK_CONFIG, visibility="example")
    for job_id in (own, shared, own_example):
        await workspaces.link_job(wid, job_id)

    listed = await client.get(f"/workspaces/{wid}", headers=as_new_user)

    deletable = {job["id"]: job["deletable"] for job in listed.json()["jobs"]}
    assert deletable == {own: True, shared: False, own_example: False}


@pytest.mark.asyncio
async def test_unlinking_a_run_keeps_shared_files_the_ledger_and_other_workspaces_intact(
    client, as_new_user, user_id
) -> None:
    import uuid

    workspace = await workspaces.create_workspace(user_id, "Senegal 2026")
    wid = workspace["id"]
    first_job = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(first_job, 1.0)
    second_job = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(second_job, 2.0)
    example_job = insert_job("someone-else", BENCHMARK_CONFIG, visibility="example")
    write_job_outputs(example_job, 3.0)

    for job_id in (first_job, second_job, example_job):
        await workspaces.link_job(wid, job_id)

    other_wid = (await workspaces.create_workspace(user_id, "Keep it here"))["id"]
    await workspaces.link_job(other_wid, first_job)

    someone_else = {"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}
    other_unlink = await client.delete(f"/workspaces/{wid}/jobs/{first_job}", headers=someone_else)
    assert other_unlink.status_code == 404

    unlinked = await client.delete(f"/workspaces/{wid}/jobs/{first_job}", headers=as_new_user)
    assert unlinked.status_code == 200, unlinked.text
    assert {job["id"] for job in unlinked.json()} == {second_job, example_job}

    # Unlinking again reports not found rather than failing silently.
    again = await client.delete(f"/workspaces/{wid}/jobs/{first_job}", headers=as_new_user)
    assert again.status_code == 404

    # Shared climatology stays because second_job also produced those bytes; first_job's
    # unique skill map leaves this workspace, while other_wid still holds first_job.
    detail = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
    labels_left = {artifact["label"] for artifact in detail["artifacts"]}
    assert "climatology_onset_doy_1998-2024" in labels_left
    assert "spatial_metrics_aifs_1-15" not in labels_left
    assert "spatial_metrics_aifs_1-15_2" in labels_left

    other_detail = (await client.get(f"/workspaces/{other_wid}", headers=as_new_user)).json()
    assert [job["id"] for job in other_detail["jobs"]] == [first_job]

    # Non-deletable shared/example runs can still be unlinked from a workspace.
    unlinked_example = await client.delete(
        f"/workspaces/{wid}/jobs/{example_job}", headers=as_new_user
    )
    assert unlinked_example.status_code == 200
    assert [job["id"] for job in unlinked_example.json()] == [second_job]

    # The user's own unlinked run is offered again for re-adding, and the ledger is intact.
    offered = (await client.get(f"/workspaces/{wid}/addable-jobs", headers=as_new_user)).json()
    assert [job["id"] for job in offered] == [first_job]
    assert len(await ledger.user_steps(user_id)) == 2


@pytest.mark.asyncio
async def test_deleting_a_workspace_clears_its_state_without_touching_jobs_or_ledger(
    client, as_new_user, user_id
) -> None:
    import sqlite3
    import uuid

    from ai_almanac.paths import database_path
    from ai_almanac.server.services import follow_ups

    workspace, session = await workspace_with_session(client, as_new_user)
    wid, session_id = workspace["id"], session["id"]
    sibling, sibling_session = await workspace_with_session(client, as_new_user)
    sibling_session_id = sibling_session["id"]

    queued_job = insert_job(user_id, BENCHMARK_CONFIG, status="running")
    finished_job = insert_job(user_id, BENCHMARK_CONFIG)
    write_job_outputs(finished_job, 1.0)
    await workspaces.link_job(wid, queued_job)
    await workspaces.link_job(wid, finished_job)
    await workspaces.name_analysis(wid, "turn-1", "Early onset check", "user")
    await workspaces.hide_analysis(wid, "turn-1")
    queued = await follow_ups.queue(wid, session_id, user_id, [queued_job], "Summarize when done")
    assert "queued" in queued

    artifacts_before = await workspaces.list_artifacts(wid)
    steps_before = await ledger.user_steps(user_id)
    assert len(artifacts_before) == 2 and len(steps_before) >= 1

    someone_else = {"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}
    other_delete = await client.delete(f"/workspaces/{wid}", headers=someone_else)
    assert other_delete.status_code == 404

    deleted = await client.delete(f"/workspaces/{wid}", headers=as_new_user)
    assert deleted.status_code == 204
    after_get = await client.get(f"/workspaces/{wid}", headers=as_new_user)
    assert after_get.status_code == 404
    second_delete = await client.delete(f"/workspaces/{wid}", headers=as_new_user)
    assert second_delete.status_code == 404

    remaining_ids = [w["id"] for w in (await client.get("/workspaces", headers=as_new_user)).json()]
    assert wid not in remaining_ids and sibling["id"] in remaining_ids

    with sqlite3.connect(database_path()) as conn:
        for table in (
            "workspace_items",
            "workspace_analyses",
            "workspace_hidden_analyses",
            "follow_ups",
        ):
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE workspace_id = ?", (wid,)
            ).fetchone()[0]
            assert count == 0, f"expected 0 rows in {table} for deleted workspace"
        ws_sessions = conn.execute(
            "SELECT id FROM chat_sessions WHERE id IN (?, ?)",
            (session_id, sibling_session_id),
        ).fetchall()
        assert [row[0] for row in ws_sessions] == [sibling_session_id]
        jobs_left = {
            row[0]
            for row in conn.execute(
                "SELECT id FROM jobs WHERE id IN (?, ?)", (queued_job, finished_job)
            ).fetchall()
        }
        assert jobs_left == {queued_job, finished_job}
        artifacts_left = conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
        assert artifacts_left == len(artifacts_before)

    assert await ledger.user_steps(user_id) == steps_before
