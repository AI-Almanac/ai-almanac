"""The assistant's workspace tools: finding and adding runs, reading the catalog and
forecast results, and refusing a workspace that is not the caller's."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_almanac.server.services import (
    workspaces,
)
from ai_almanac.server.services.chat_state import ChatScope
from ai_almanac.server.services.llm import (
    chat_deps,
)
from ai_almanac.server.services.primitives import inspection, runs
from ai_almanac.server.services.primitives import workspace as workspace_tools
from tests.helpers.files import write_season_nc
from tests.helpers.records import insert_job
from tests.helpers.tool_calls import tool_ctx
from tests.helpers.workspaces import workspace_with_session


async def test_promote_session_links_jobs_and_rescopes(client, as_new_user) -> None:
    scope = {"kind": "benchmark_run_group", "key": "run-1", "title": "Run 1", "job_ids": []}
    response = await client.post(
        "/chat/sessions", headers=as_new_user, json={"title": "Run 1 chat", "scope": scope}
    )
    session = response.json()
    response = await client.post(
        "/workspaces/promote", headers=as_new_user, json={"session_id": session["id"]}
    )
    assert response.status_code == 201, response.text
    workspace = response.json()
    assert workspace["name"] == "Run 1 chat"
    response = await client.get(f"/chat/sessions/{session['id']}", headers=as_new_user)
    assert response.json()["scope"] == {
        "kind": "workspace",
        "key": workspace["id"],
        "title": "Run 1 chat",
        "job_ids": [],
    }
    listed = await client.get(
        "/chat/sessions",
        headers=as_new_user,
        params={"scope_kind": "workspace", "scope_key": workspace["id"]},
    )
    assert [s["id"] for s in listed.json()] == [session["id"]]


@pytest.mark.asyncio
async def test_a_run_made_elsewhere_is_found_by_its_name_and_added(
    client, as_new_user, user_id
) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    ctx = tool_ctx(user_id, session["id"], workspace["id"])
    september = insert_job(
        user_id,
        {
            "blend_name": "AIFS-FuXi Ethiopia Blend",
            "model_names": ["aifs", "fuxi"],
            "region_id": "ethiopia",
            "blend_params": {"training_years": "2008:2018"},
        },
        job_type="blend",
    )
    insert_job(
        user_id,
        {
            "blend_name": "GraphCast-FuXi India Blend",
            "model_names": ["graphcast", "fuxi"],
            "region_id": "india",
        },
        job_type="blend",
    )

    found = await workspace_tools.find_runs(
        ctx, kind="blend", name="aifs fuxi", region_id="ethiopia"
    )

    [run] = found["runs"]
    assert (run["name"], run["models"], run["training_years"]) == (
        "AIFS-FuXi Ethiopia Blend",
        ["aifs", "fuxi"],
        "2008:2018",
    )
    assert not run["in_workspace"]
    await workspace_tools.add_job(ctx, job_id=run["job_id"])
    [again] = (await workspace_tools.find_runs(ctx, name="AIFS-FuXi"))["runs"]
    assert again["job_id"] == september and again["in_workspace"]


@pytest.mark.asyncio
async def test_finding_runs_never_shows_another_users_runs(client, as_new_user, user_id) -> None:
    workspace, session = await workspace_with_session(client, as_new_user)
    config = {"blend_name": "Amhara blend"}
    owned = insert_job(user_id, config, job_type="blend")
    insert_job("someone-else", config, job_type="blend")

    found = await workspace_tools.find_runs(tool_ctx(user_id, session["id"], workspace["id"]))

    assert [run["job_id"] for run in found["runs"]] == [owned]


_FORECAST_CSV = """id,time,cv_week1,cv_week2,cv_week3,cv_week4,cv_later,lat,lon
a,2026-07-01,0.6,0.2,0.1,0.05,0.05,9.0,38.0
b,2026-07-01,0.2,0.5,0.2,0.05,0.05,9.5,38.5
a,2026-07-08,0.1,0.1,0.1,0.1,0.6,9.0,38.0
"""


@pytest.mark.asyncio
async def test_a_forecasts_results_and_raw_season_are_readable_once_it_is_linked(
    client, as_new_user, user_id
) -> None:
    from ai_almanac.server.services.forecast_pipeline import season_output_name
    from ai_almanac.server.services.storage import get_storage

    workspace, session = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    job_id = insert_job(user_id, {"blend_id": "b1"}, job_type="forecast")
    output = Path(get_storage().job_output_uri(job_id)[0])
    (output / "blended_forecast_probabilities.csv").write_text(_FORECAST_CSV)
    write_season_nc(output / season_output_name("aifs"))
    ctx = tool_ctx(user_id, session["id"], wid)

    unlinked = await runs.get_forecast_results(ctx, job_id=job_id)
    assert "not linked" in unlinked["error"]
    await workspaces.link_job(wid, job_id)

    results = await runs.get_forecast_results(ctx, job_id=job_id)
    first, second = results["issue_dates"]
    assert first["issue_date"] == "2026-07-01" and first["points"] == 2
    assert first["mean_probability"]["week1"] == 0.4
    assert first["most_likely_window_points"] == {
        "week1": 1,
        "week2": 1,
        "week3": 0,
        "week4": 0,
        "later": 0,
    }
    assert second["most_likely_window_points"]["later"] == 1

    season = await workspaces.resolve(wid, "aifs_season_forecast")
    assert season["kind"] == "dataset"


@pytest.mark.asyncio
async def test_a_workspace_tool_refuses_a_workspace_that_is_not_the_callers(
    client, as_new_user, user_id
) -> None:
    """A session's scope says where it points; the tools still check whose workspace it is."""
    owner = {"X-Forwarded-User": "workspace-owner"}
    theirs = (await client.post("/workspaces", headers=owner, json={"name": "Theirs"})).json()
    _, session = await workspace_with_session(client, as_new_user)

    scope = ChatScope(kind="workspace", key=theirs["id"], job_ids=[])
    deps = await chat_deps(user_id, session["id"], scope)
    result = await inspection.list_artifacts(SimpleNamespace(deps=deps))

    assert result == {"error": "This workspace is not available in this conversation."}
