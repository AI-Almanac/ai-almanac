"""What a workspace says about each run: its area, its onset definition, and how long a
run like it is expected to take."""

from __future__ import annotations

import uuid

import pytest

from ai_almanac.server.services import onset_rules, run_summaries, workspaces
from tests.helpers.records import benchmark_config, insert_job, ran_for
from tests.helpers.workspaces import workspace_with_session

AMHARA_ZONES = ["East Gojjam", "North Gondar"]
_AMHARA = {"level": "adm2", "units": AMHARA_ZONES}


def test_the_onset_threshold_is_never_a_param_the_rule_is_built_or_checked_with() -> None:
    settings = {"wet_threshold": 15.0, "wet_spell": 5}

    assert "wet_threshold" not in onset_rules.resolved_rule_params("legacy", None, settings)
    assert onset_rules.onset_rule_errors("legacy", {"wet_threshold": 15.0})
    assert onset_rules.resolved_definition("legacy", None, settings)["wet_threshold"] == 15.0


# --- expected duration -----------------------------------------------------------


def _job(config: dict, status: str = "running", minutes: int | None = None, **fields) -> dict:
    return {
        "job_type": "benchmark",
        "status": status,
        "config": config,
        "created_at": "2026-06-01T00:00:00",
        "started_at": "2026-06-01T01:00:00",
        "completed_at": None if minutes is None else f"2026-06-01T01:{minutes:02d}:00",
        **fields,
    }


def _finished(config: dict, minutes: int, **fields) -> dict:
    return _job(config, "complete", minutes, **fields)


def test_expected_seconds_matches_similar_finished_runs_and_ignores_other_shapes() -> None:
    median_history = [_finished(benchmark_config(), minutes) for minutes in (10, 40, 20)]
    for status in ("running", "queued"):
        assert (
            run_summaries.expected_seconds(_job(benchmark_config(), status), median_history)
            == 20 * 60
        )
    assert run_summaries.expected_seconds(_finished(benchmark_config(), 5), median_history) is None

    similar_span = [_finished(benchmark_config(years=(2004, 2024)), 12)]
    assert run_summaries.expected_seconds(_job(benchmark_config()), similar_span) == 12 * 60

    mismatched = [
        _finished(benchmark_config(years=(2020, 2024)), 10),
        _finished({**benchmark_config(), "region_id": "india"}, 10),
        _finished(benchmark_config(), 10, job_type="blend"),
        _finished({**benchmark_config(), "model_names": ["a", "b"]}, 10),
        _job(benchmark_config(), "failed", 10),
    ]
    for past in mismatched:
        assert run_summaries.expected_seconds(_job(benchmark_config()), [past]) is None


def test_expected_seconds_matches_study_area_and_bounds_new_areas_by_whole_region() -> None:
    whole_region = [_finished(benchmark_config(), minutes) for minutes in (7, 8, 9)]
    zones = benchmark_config(focus_area=_AMHARA)

    assert run_summaries.expected_seconds(_job(zones), whole_region) is None
    assert run_summaries.expected_seconds(_job(benchmark_config()), [_finished(zones, 2)]) is None

    reordered = _finished(
        benchmark_config(
            focus_area={
                "level": "adm2",
                "units": list(reversed(AMHARA_ZONES)),
                "geometry": {"type": "FeatureCollection", "features": []},
            }
        ),
        2,
    )
    assert run_summaries.expected_seconds(_job(zones), [*whole_region, reordered]) == 2 * 60

    for other_area in (
        {"level": "adm2", "units": ["East Gojjam"]},
        {"level": "adm1", "units": AMHARA_ZONES},
        {"lat_min": 9, "lat_max": 14, "lon_min": 36, "lon_max": 40},
    ):
        past = _finished(benchmark_config(focus_area=other_area), 2)
        assert run_summaries.expected_seconds(_job(zones), [past]) is None
        assert (
            run_summaries.expected_seconds(_job(benchmark_config(focus_area=other_area)), [past])
            == 120
        )

    smaller_area = _finished(benchmark_config(focus_area={"level": "adm2", "units": ["Awi"]}), 1)
    running_zones = _job(zones)
    assert (
        run_summaries.longest_likely_seconds(running_zones, [*whole_region, smaller_area]) == 8 * 60
    )
    assert run_summaries.longest_likely_seconds(running_zones, [smaller_area]) is None
    assert run_summaries.longest_likely_seconds(_job(benchmark_config()), whole_region) is None
    assert running_zones["config"]["romp_params"]["focus_area"] == _AMHARA


@pytest.mark.asyncio
async def test_history_is_read_per_owner_and_per_kind_of_job(client, as_new_user, user_id) -> None:
    from ai_almanac.server.services import job_history

    other = str(uuid.uuid4())
    for _ in range(job_history.HISTORY_JOBS + 5):
        insert_job(other, benchmark_config(), **ran_for(30))
    insert_job(user_id, benchmark_config(), **ran_for(10))
    insert_job(user_id, benchmark_config(), status="failed", **ran_for(None))

    history = await job_history.finished_jobs_of(
        [(user_id, "benchmark"), (other, "benchmark"), (user_id, "blend")]
    )

    assert len(history[(other, "benchmark")]) == job_history.HISTORY_JOBS
    assert [run_summaries.run_seconds(job) for job in history[(user_id, "benchmark")]] == [600]
    assert history[(user_id, "blend")] == []
    assert await job_history.finished_jobs_of([]) == {}


# --- the workspace's run list ----------------------------------------------------


@pytest.mark.asyncio
async def test_a_workspaces_runs_say_their_area_definition_and_expected_time(
    client, as_new_user, user_id
) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)
    zones = benchmark_config(
        focus_area={"level": "adm2", "units": AMHARA_ZONES},
        onset_rule="two_stage",
        onset_rule_params={"stage1_mm": 15.0},
    )
    for minutes in (10, 30):
        insert_job(user_id, zones, **ran_for(minutes))
    running = insert_job(user_id, zones, status="running", **ran_for(None))
    whole_region = insert_job(
        user_id, benchmark_config(years=(2020, 2024)), status="queued", **ran_for(None)
    )
    for job_id in (running, whole_region):
        await workspaces.link_job(workspace["id"], job_id)

    body = (await client.get(f"/workspaces/{workspace['id']}", headers=as_new_user)).json()
    jobs = {job["id"]: job for job in body["jobs"]}

    assert jobs[running]["area_of_interest"] == AMHARA_ZONES
    assert jobs[running]["onset_definition"] == {
        "name": "Two-stage",
        "description": onset_rules.onset_rules()["two_stage"]["description"],
        "is_default": False,
        "changes": [
            {
                "label": "First stage rain",
                "short_label": "first stage rain",
                "value": 15.0,
                "unit": "mm",
                "default": 10.0,
            }
        ],
    }
    assert jobs[running]["expected_seconds"] == 20 * 60
    assert jobs[running]["started_at"] == "2026-01-01T01:00:00"
    assert jobs[whole_region]["area_of_interest"] is None
    assert jobs[whole_region]["onset_definition"]["is_default"] is True
    assert jobs[whole_region]["expected_seconds"] is None
