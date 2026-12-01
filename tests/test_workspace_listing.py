"""How the workspace listing places a file under the runs it came from (D-R18)."""

from __future__ import annotations

import pytest

from ai_almanac.server.services import ledger, workspaces
from tests.helpers import ledger_reads


def _step(step_id: str, created_at: str, outputs: list[str], inputs: list[str], job_id=None):
    return {
        "id": step_id,
        "created_at": created_at,
        "primitive": "job" if job_id else "romp.compare",
        "job_id": job_id,
        "turn_id": None if job_id else "turn-analysis",
        "outputs": outputs,
        "inputs": [{"role": f"in{i}", "artifact_id": aid} for i, aid in enumerate(inputs)],
        "parent_step_ids": [],
    }


def _artifact(artifact_id: str, step_id: str) -> dict:
    return {
        "id": artifact_id,
        "label": artifact_id,
        "provenance_step_id": step_id,
        "storage_key": f"{artifact_id}.nc",
        "filename": f"{artifact_id}.nc",
        "kind": "metrics",
        "format": "netcdf",
        "added_at": "2026-09-25T00:00:00",
        "summary": {},
    }


STEPS = {
    "s-bench-a": _step("s-bench-a", "2026-09-01", ["a"], [], job_id="job-a"),
    "s-bench-b": _step("s-bench-b", "2026-09-02", ["b"], [], job_id="job-b"),
    "s-blend": _step("s-blend", "2026-09-03", ["blended"], ["a", "b"], job_id="job-blend"),
    "s-diff": _step("s-diff", "2026-09-04", ["diff"], ["a", "b"]),
    "s-fig": _step("s-fig", "2026-09-05", ["fig"], ["diff", "blended"]),
    "s-upload": _step("s-upload", "2026-09-06", ["upload"], []),
}


def _item(artifact_id: str, step_id: str) -> dict:
    return workspaces.listing_item(
        _artifact(artifact_id, step_id), STEPS, workspaces.producer_index(STEPS)
    )


def test_a_derived_file_is_placed_under_every_run_its_inputs_came_from() -> None:
    assert _item("diff", "s-diff")["run_job_ids"] == ["job-a", "job-b"]


def test_ancestry_stops_at_the_nearest_run() -> None:
    assert _item("blended", "s-blend")["run_job_ids"] == ["job-blend"]
    assert _item("fig", "s-fig")["run_job_ids"] == ["job-a", "job-b", "job-blend"]


def test_a_file_with_no_run_upstream_has_no_runs_and_keeps_its_turn() -> None:
    item = _item("upload", "s-upload")
    assert item["run_job_ids"] == []
    assert item["turn_id"] == "turn-analysis"


def test_identical_bytes_from_two_runs_belong_to_both() -> None:
    steps = {
        **STEPS,
        "s-bench-a2": _step("s-bench-a2", "2026-09-07", ["a"], [], job_id="job-a2"),
    }
    item = workspaces.listing_item(
        _artifact("a", "s-bench-a"), steps, workspaces.producer_index(steps)
    )
    assert item["run_job_ids"] == ["job-a", "job-a2"]


@pytest.mark.asyncio
async def test_approval_times_says_when_each_approval_was_given(user_id) -> None:
    approval_id = await ledger.record_approval(
        ledger.Attribution.by_user(user_id), "submit_benchmark", {"a": 1}
    )
    times = await workspaces.approval_times({approval_id, "unknown"})
    assert times == {approval_id: (await ledger_reads.get_approval(approval_id))["created_at"]}
    assert await workspaces.approval_times(set()) == {}


def test_triage_fields_format_study_areas_and_season_phases() -> None:
    from datetime import date

    from ai_almanac.server.routers.workspaces import _triage_fields
    from ai_almanac.server.services import workspace_settings
    from ai_almanac.server.services.focus_area import FocusBox, FocusUnits
    from ai_almanac.server.services.seasons import SeasonWindow

    kiremt = SeasonWindow(
        name="Kiremt",
        onset_search_start="05-01",
        reference_onset="06-01",
        last_issue_date="07-31",
    )

    # Upcoming, single sub-national area
    upcoming = _triage_fields(
        {
            "settings_json": workspace_settings.serialize(
                workspace_settings.WorkspaceSettings(
                    season=kiremt,
                    season_year=2026,
                    study_area=FocusUnits(level="adm1", iso="KEN", units=["Kitui"]),
                )
            )
        },
        today=date(2026, 4, 10),
        counts=(2, 1),
        country_names={"KEN": "Kenya"},
    )
    assert upcoming == {
        "study_area": "Kenya · Kitui",
        "season_badge": "Kiremt 2026 · Upcoming",
        "season_phase": "upcoming",
        "run_count": 2,
        "failed_run_count": 1,
    }

    # In season, multiple areas
    in_season = _triage_fields(
        {
            "settings_json": workspace_settings.serialize(
                workspace_settings.WorkspaceSettings(
                    season=kiremt,
                    season_year=2026,
                    study_area=FocusUnits(
                        level="adm1", iso="KEN", units=["Kitui", "Machakos", "Makueni"]
                    ),
                )
            )
        },
        today=date(2026, 6, 15),
        counts=(0, 0),
        country_names={"KEN": "Kenya"},
    )
    assert in_season["study_area"] == "Kenya · 3 areas"
    assert in_season["season_badge"] == "Kiremt 2026 · In season"
    assert in_season["season_phase"] == "in_season"

    # Ended, whole country (adm0)
    ended = _triage_fields(
        {
            "settings_json": workspace_settings.serialize(
                workspace_settings.WorkspaceSettings(
                    season=kiremt,
                    season_year=2026,
                    study_area=FocusUnits(level="adm0", iso="KEN", units=["Kenya"]),
                )
            )
        },
        today=date(2026, 9, 1),
        counts=(1, 0),
        country_names={"KEN": "Kenya"},
    )
    assert ended["study_area"] == "Kenya"
    assert ended["season_badge"] == "Kiremt 2026 · Ended"
    assert ended["season_phase"] == "ended"

    # FocusBox with no explicit season
    box_only = _triage_fields(
        {
            "settings_json": workspace_settings.serialize(
                workspace_settings.WorkspaceSettings(
                    study_area=FocusBox(lat_min=3.0, lat_max=15.0, lon_min=33.0, lon_max=48.0)
                )
            )
        },
        today=date(2026, 6, 15),
        counts=(0, 0),
    )
    assert box_only == {
        "study_area": "3°N–15°N, 33°E–48°E",
        "season_badge": None,
        "season_phase": None,
        "run_count": 0,
        "failed_run_count": 0,
    }


@pytest.mark.asyncio
async def test_list_workspaces_returns_triage_metadata_and_groups_runs_by_run_id(
    client, as_new_user, user_id
) -> None:
    from tests.helpers.records import BENCHMARK_CONFIG, insert_job

    ws_a = (
        await client.post(
            "/workspaces",
            headers=as_new_user,
            json={
                "name": "Ethiopia Kiremt",
                "settings": {
                    "season": {
                        "name": "Kiremt",
                        "onset_search_start": "05-01",
                        "reference_onset": "06-01",
                        "last_issue_date": "07-31",
                    },
                    "season_year": 2020,
                    "study_area": {
                        "level": "adm1",
                        "iso": "ETH",
                        "units": ["Amhara", "Oromia", "Tigray"],
                    },
                },
            },
        )
    ).json()

    ws_b = (
        await client.post(
            "/workspaces",
            headers=as_new_user,
            json={
                "name": "Box workspace",
                "settings": {
                    "study_area": {
                        "lat_min": 3.0,
                        "lat_max": 15.0,
                        "lon_min": 33.0,
                        "lon_max": 48.0,
                    }
                },
            },
        )
    ).json()

    # Two multi-model benchmark jobs sharing one run_id (one failed, one complete) -> 1 run, 1 failed.
    j1 = insert_job(user_id, BENCHMARK_CONFIG, status="complete", run_id="multi-run-1")
    j2 = insert_job(user_id, BENCHMARK_CONFIG, status="failed", run_id="multi-run-1")
    # One standalone blend job (no run_id) -> 1 additional run.
    j3 = insert_job(user_id, {"blend_name": "Kiremt blend"}, job_type="blend", status="complete")
    for jid in (j1, j2, j3):
        await workspaces.link_job(ws_a["id"], jid)

    response = await client.get("/workspaces", headers=as_new_user)
    assert response.status_code == 200, response.text
    by_id = {ws["id"]: ws for ws in response.json()}

    assert by_id[ws_a["id"]]["study_area"] == "Ethiopia · 3 areas"
    assert by_id[ws_a["id"]]["season_badge"] == "Kiremt 2020 · Ended"
    assert by_id[ws_a["id"]]["season_phase"] == "ended"
    assert by_id[ws_a["id"]]["run_count"] == 2
    assert by_id[ws_a["id"]]["failed_run_count"] == 1

    assert by_id[ws_b["id"]]["study_area"] == "3°N–15°N, 33°E–48°E"
    assert by_id[ws_b["id"]]["season_badge"] is None
    assert by_id[ws_b["id"]]["season_phase"] is None
    assert by_id[ws_b["id"]]["run_count"] == 0
    assert by_id[ws_b["id"]]["failed_run_count"] == 0


def test_triage_fields_degrade_gracefully_on_corrupt_or_incompatible_settings():
    from datetime import date

    from ai_almanac.server.routers.workspaces import _triage_fields

    today = date(2026, 6, 15)
    for bad_settings in ("{not valid json", "[]", '{"season": {"name": 123}}'):
        triage = _triage_fields({"id": "ws-bad", "settings_json": bad_settings}, today, (2, 1), {})
        assert triage == {
            "study_area": None,
            "season_badge": None,
            "season_phase": None,
            "run_count": 2,
            "failed_run_count": 1,
        }
