"""The workspace summary: season state, setup, latest forecast and headline skill."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from ai_almanac.server.services import workspace_display
from ai_almanac.server.services import workspace_summary as summary
from ai_almanac.server.services.forecast_pipeline import ArchiveLayout, ForecastModel, plan_season
from ai_almanac.server.services.metrics import GridInfo, JobMetrics
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.services.workspace_settings import WorkspaceSettings
from tests.helpers.records import insert_job

KIREMT = SeasonWindow(name="Kiremt", onset_search_start="05-01", last_issue_date="07-31")

_POOLED_CSV = """id,brier,rps,auc,n,model,cv_method,brier_skill,rps_skill,AUC diff
ALL,0.52,0.44,0.87,70175,blended_model,global,0.0486,0.1152,0.89
ALL,0.55,0.50,0.86,70175,unc_clim_raw,raw,0.0,0.0,0.0
"""

_FORECAST_CSV = """id,time,cv_week1,cv_week2,cv_week3,cv_week4,cv_later,lat,lon
a,2026-07-01,0.6,0.2,0.1,0.05,0.05,9.0,38.0
a,2026-05-04,0.1,0.1,0.1,0.1,0.6,9.0,38.0
b,2026-07-01,0.2,0.5,0.2,0.05,0.05,9.5,38.5
"""


def _job(job_type: str, config: dict, *, status="complete", created="2026-06-01", run_id=None):
    return {
        "id": f"{job_type}-{created}",
        "job_type": job_type,
        "status": status,
        "run_id": run_id,
        "created_at": created,
        "config": config,
        "metrics_cache": None,
    }


def _metrics(job_id: str, rows: dict[str, dict[str, float]], window: str = "1-15") -> JobMetrics:
    stat = {"min": 0, "max": 0, "p25": 0, "p50": 0, "p75": 0, "p90": 0, "unit": "days"}
    return JobMetrics.model_validate(
        {
            "job_id": job_id,
            "windows": [
                {
                    "window": window,
                    "model": model,
                    "tolerance_days": 3,
                    "metrics": {name: {**stat, "mean": mean} for name, mean in metrics.items()},
                }
                for model, metrics in rows.items()
            ],
        }
    )


def test_blend_headline_only_counts_scored_weekly_years() -> None:
    job = _job(
        "blend", {"blend_params": {"cv_holdout_years": "2015:2020", "true_holdout_years": "2021"}}
    )
    annual = "year,model,rps\n" + "".join(
        f"{year},blended_model,0.45\n" for year in range(2015, 2022)
    )
    pooled = _POOLED_CSV.replace("70175", "252")
    partial = summary.blend_skill(job, pooled.replace("0.1152", "NaN"), annual)
    assert partial.rps_skill is None and partial.brier_skill == 0.0486
    skill = summary.blend_skill(job, pooled, annual)
    assert skill.holdout_years == "2015–2020 (cross-validation) · 2021 (true holdout)"
    gap = annual.replace("2017,blended_model", "2017,blended_forest")
    assert summary.blend_skill(job, pooled, gap).holdout_years == (
        "2015–2016, 2018–2020 (cross-validation) · 2021 (true holdout)"
    )


@pytest.mark.asyncio
async def test_blend_reads_overlap_and_keep_pooled_skill_when_annual_scores_fail(monkeypatch):
    job = _job("blend", {"blend_params": {"cv_holdout_years": "2015:2020"}})
    both_started = asyncio.Barrier(2)

    async def read_summary(job_id, artifacts, table):
        await both_started.wait()
        if table == "yearly":
            raise OSError("Annual summary unavailable")
        return _POOLED_CSV

    monkeypatch.setattr(summary, "list_job_artifacts", AsyncMock(return_value=[]))
    monkeypatch.setattr(summary.blend_summaries, "read_summary", read_summary)

    skill = await asyncio.wait_for(summary._blend_skill_of(job), timeout=2)
    assert skill is not None and skill.rps_skill == 0.1152
    assert skill.holdout_years == "Planned 2015–2020 (cross-validation)"


def test_season_summary_tracks_phase_chosen_year_and_country_defaults() -> None:
    upcoming = summary.season_summary(WorkspaceSettings(season=KIREMT), date(2027, 3, 1))
    in_season = summary.season_summary(WorkspaceSettings(season=KIREMT), date(2026, 6, 10))
    ended = summary.season_summary(WorkspaceSettings(), date(2026, 11, 9))

    assert (upcoming.name, upcoming.phase, upcoming.is_default) == ("Kiremt", "upcoming", False)
    assert (upcoming.first_issue_date, upcoming.last_issue_date) == (
        date(2027, 5, 1),
        date(2027, 7, 31),
    )
    assert (in_season.name, in_season.phase, in_season.is_default) == ("Kiremt", "in_season", False)
    assert (ended.name, ended.phase, ended.is_default) == ("Rainy season", "ended", True)

    today = date(2026, 11, 23)
    chosen = summary.season_summary(WorkspaceSettings(season_year=2026), today)
    ahead = summary.season_summary(WorkspaceSettings(season_year=2027), today)
    assert (chosen.year, chosen.phase) == (2026, "ended")
    assert (ahead.year, ahead.phase) == (2027, "upcoming")
    assert summary.season_summary(WorkspaceSettings(), today).year == 2026

    spring = date(2026, 3, 1)
    ethiopia = summary.season_summary(WorkspaceSettings(), spring, "ETH")
    unnamed = summary.season_summary(WorkspaceSettings(), spring, "KEN")
    own = summary.season_summary(WorkspaceSettings(season=SeasonWindow(name="Belg")), spring, "ETH")
    assert (ethiopia.name, ethiopia.is_default) == ("Kiremt", True)
    assert ethiopia.first_issue_date == unnamed.first_issue_date == date(2026, 5, 1)
    assert unnamed.name == "Rainy season"
    assert (own.name, own.is_default) == ("Belg", False)


def test_setup_names_the_observations_and_deduplicates_models_with_display_names() -> None:
    jobs = [
        _job(
            "blend",
            {"model_names": ["aifs_v2", "graphcast_0_25", "fuxi"], "region_id": "ethiopia"},
            created="2026-06-02",
        ),
        _job(
            "benchmark",
            {
                "model_name": "aifs_v2",
                "model_display_name": "AIFS v2",
                "region_id": "ethiopia",
                "dataset_config": {"source_name": "CHIRPS Ethiopia"},
            },
            created="2026-06-01",
        ),
        _job(
            "benchmark",
            {"model_name": "graphcast_0_25", "model_display_name": "Graphcast 0.25"},
            created="2026-06-01",
        ),
    ]
    setup = summary.setup_summary(jobs, "Ethiopia")
    assert setup.region == "Ethiopia"
    assert setup.observations == "CHIRPS Ethiopia"
    assert setup.models == ["AIFS v2", "fuxi", "Graphcast 0.25"]
    assert summary.most_common_region(jobs) == "ethiopia"


@pytest.mark.asyncio
async def test_headline_preserves_single_scores_without_claiming_comparable_coverage(monkeypatch):
    area = {"level": "adm2", "units": ["Shewa"]}
    job = _job("benchmark", {"romp_params": {"focus_area": area}})
    cached = _metrics(job["id"], {"AIFS": {"mean_mae": 3}, "climatology": {"mean_mae": 6}})
    cached.grid = GridInfo(lats=[9.0], lons=[38.0])
    job["metrics_cache"] = cached.model_dump(mode="json")

    async def jobs(_workspace_id):
        return [job]

    monkeypatch.setattr(summary, "_linked_jobs", jobs)
    headlines = await summary.job_headlines("workspace")
    assert headlines[job["id"]].mae_days == 3
    assert headlines[job["id"]].coverage is None
    assert headlines[job["id"]].climatology_mae_days is None
    job["config"]["romp_params"]["focus_area"] = {
        "lat_min": 8,
        "lat_max": 10,
        "lon_min": 37,
        "lon_max": 39,
    }
    headlines = await summary.job_headlines("workspace")
    assert headlines[job["id"]].mae_days == 3
    assert headlines[job["id"]].coverage is None
    assert headlines[job["id"]].climatology_mae_days is None


@pytest.mark.asyncio
async def test_unknown_legacy_samples_never_produce_a_winner(monkeypatch):
    jobs = []
    for model, lon, score in [("AIFS", 38.0, 3), ("FuXi", 39.0, 5)]:
        area = {"level": "adm2", "units": ["Shewa"]}
        job = _job("benchmark", {"romp_params": {"focus_area": area}}, run_id="comparison")
        job["id"] = model
        cached = _metrics(model, {model: {"mean_mae": score}, "climatology": {"mean_mae": 8}})
        cached.grid = GridInfo(lats=[9], lons=[lon])
        job["metrics_cache"] = cached.model_dump(mode="json")
        jobs.append(job)

    async def linked(_workspace_id):
        return jobs

    monkeypatch.setattr(summary, "_linked_jobs", linked)
    assert await summary.job_headlines("workspace") == {}
    assert await summary._skill(jobs) is None


def test_headline_names_scored_places_and_does_not_rank_different_coverage() -> None:
    from ai_almanac.server.services.focus_area import CellCoverage

    a = _metrics("a", {"AIFS": {"mean_mae": 5.0}})
    b = _metrics("b", {"FuXi": {"mean_mae": 4.0}})
    selected = CellCoverage(cells=7, by_area={"South West Shewa": 7, "West Shewa": 0})
    for result in (a, b):
        result.windows[0].coverage = selected
    headline = summary.benchmark_skill({"a": a, "b": b})
    assert headline and headline.coverage == selected and headline.model == "FuXi"
    b.windows[0].coverage_by_metric["mean_mae"] = CellCoverage(
        cells=4, by_area={"South West Shewa": 4, "West Shewa": 0}
    )
    assert summary.benchmark_skill({"a": a, "b": b}) is None


def test_headline_requires_all_scores_and_compares_the_winners_own_baseline():
    from ai_almanac.server.services.focus_area import CellCoverage

    a = _metrics("a", {"AIFS": {"mean_mae": 2}, "climatology": {"mean_mae": 3}})
    b = _metrics("b", {"FuXi": {"mean_mae": 7}, "climatology": {"mean_mae": 10}})
    west = CellCoverage(cells=1, by_area={"Shewa": 1}, cell_signature="west")
    east = west.model_copy(update={"cell_signature": "east"})
    for row in [*a.windows, *b.windows]:
        row.coverage = west
    assert summary.benchmark_skill({"a": a, "b": None}) is None
    best = summary.benchmark_skill({"a": a, "b": b})
    assert best and best.climatology_mae_days == 3
    a.windows[1].coverage = east
    best = summary.benchmark_skill({"a": a, "b": b})
    assert best and best.climatology_mae_days is None
    b.windows[0].coverage = east
    assert summary.benchmark_skill({"a": a, "b": b}) is None
    del b.windows[0].metrics["mean_mae"]
    assert summary.benchmark_skill({"a": a, "b": b}) is None


def test_custom_reference_is_not_a_competing_forecast_model() -> None:
    job = _metrics("a", {"AIFS": {"mean_mae": 2}, "FuXi": {"mean_mae": 3}})
    assert summary.benchmark_skill({"a": job}) is None
    skill = summary.benchmark_skill({"a": job}, {"a": "FuXi"})
    assert skill and skill.model == "FuXi" and skill.mae_days == 3
    assert skill.climatology_mae_days is None
    ids = summary.benchmark_model_ids(
        [{"id": "a", "config": {"model_name": "FuXi", "ref_model": "AIFS"}}]
    )
    renamed = summary.benchmark_skill({"a": job}, {"a": "FuXi operational"}, ids)
    assert renamed and renamed.model == "FuXi operational" and renamed.mae_days == 3
    reference_only = _metrics("a", {"AIFS": {"mean_mae": 2}})
    assert summary.benchmark_skill({"a": reference_only}, {"a": "FuXi operational"}, ids) is None
    del job.windows[1].metrics["mean_mae"]
    assert summary.benchmark_skill({"a": job}, {"a": "FuXi"}) is None


def test_benchmark_skill_is_the_lowest_onset_error_over_the_shortest_window() -> None:
    metrics = {
        "job-aifs": _metrics(
            "job-aifs", {"AIFS": {"mean_mae": 6.42}, "climatology": {"mean_mae": 11.9}}
        ),
        "job-fuxi": _metrics(
            "job-fuxi", {"FuXi": {"mean_mae": 6.61}, "climatology": {"mean_mae": 11.9}}
        ),
    }
    skill = summary.benchmark_skill(metrics)
    assert skill is not None
    assert (skill.job_id, skill.model, skill.mae_days) == ("job-aifs", "AIFS", 6.4)
    assert (skill.climatology_mae_days, skill.window) == (11.9, "1-15")

    named = summary.benchmark_skill(metrics, {"job-aifs": "AIFS v2"})
    assert named is not None and named.model == "AIFS v2"

    longer_only = {"j": _metrics("j", {"AIFS": {"mean_mae": 12.0}}, window="16-30")}
    assert summary.benchmark_skill(longer_only).window == "16-30"
    assert summary.benchmark_skill({}) is None


# --- endpoint -------------------------------------------------------------------


def _output_dir(job_id: str) -> Path:
    from ai_almanac.server.services.storage import get_storage

    output, _ = get_storage().job_output_uri(job_id)
    return Path(output)


@pytest.mark.asyncio
async def test_the_summary_endpoint_reads_the_newest_blend_and_forecast(
    client, as_new_user, user_id
) -> None:
    from ai_almanac.server.services import workspaces
    from ai_almanac.server.services.artifacts import index_job_artifacts

    response = await client.post("/workspaces", headers=as_new_user, json={"name": "Kiremt"})
    wid = response.json()["id"]

    blend_id = insert_job(
        user_id,
        {
            "blend_name": "AIFS-FuXi Ethiopia Blend",
            "model_names": ["aifs", "fuxi"],
            "region_id": "ethiopia",
            "blend_params": {"cv_holdout_years": "2019:2024"},
        },
        job_type="blend",
        created_at="2026-06-01T00:00:00",
    )
    (_output_dir(blend_id) / "summary_models_pooled_fixed_cutoff_2019_2024.csv").write_text(
        _POOLED_CSV
    )
    forecast_id = insert_job(
        user_id,
        {"blend_id": blend_id, "region_id": "ethiopia"},
        job_type="forecast",
        created_at="2026-07-02T00:00:00",
    )
    (_output_dir(forecast_id) / "blended_forecast_probabilities.csv").write_text(_FORECAST_CSV)
    newer_failed = insert_job(
        user_id,
        {"blend_name": "Retry", "region_id": "ethiopia"},
        job_type="blend",
        status="failed",
        created_at="2026-06-05T00:00:00",
    )
    for job_id in (blend_id, forecast_id):
        await index_job_artifacts(job_id)
        await workspaces.link_job(wid, job_id)
    await workspaces.link_job(wid, newer_failed)

    response = await client.get(f"/workspaces/{wid}/summary", headers=as_new_user)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["season"]["is_default"] is True
    assert body["season"]["name"] == "Kiremt", "the region's own name for its rainy season"
    assert body["setup"]["region"] == "Ethiopia"
    assert body["setup"]["models"] == ["aifs", "fuxi"]
    assert body["latest_forecast"]["blend_name"] == "AIFS-FuXi Ethiopia Blend"
    assert body["latest_forecast"]["last_issue_date"] == "2026-07-01"
    assert body["skill"]["kind"] == "blend", "the newest finished blend, not a newer failed one"
    assert body["skill"]["rps_skill"] == pytest.approx(0.1152)
    assert body["skill"]["holdout_years"] == "Planned 2019–2024 (cross-validation)"

    detail = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
    headlines = {job["job_type"]: job["headline"] for job in detail["jobs"]}
    assert headlines["blend"]["kind"] == "blend"
    assert headlines["blend"]["rps_skill"] == pytest.approx(0.1152)
    assert headlines["forecast"]["kind"] == "forecast"
    assert headlines["forecast"]["last_issue_date"] == "2026-07-01"


@pytest.mark.asyncio
async def test_a_finished_forecasts_table_is_read_once_however_often_it_is_shown(
    client, as_new_user, user_id, monkeypatch
) -> None:
    from ai_almanac.server.services import workspaces
    from ai_almanac.server.services.storage import get_storage

    response = await client.post("/workspaces", headers=as_new_user, json={"name": "Kiremt"})
    wid = response.json()["id"]
    blend_id = insert_job(user_id, {"blend_name": "Kiremt blend"}, job_type="blend")
    forecast_id = insert_job(user_id, {"blend_id": blend_id}, job_type="forecast")
    (_output_dir(forecast_id) / "blended_forecast_probabilities.csv").write_text(_FORECAST_CSV)
    await workspaces.link_job(wid, forecast_id)
    storage = type(get_storage())
    read_text = storage.read_result_text
    tables_read = []

    def counting(self, job_id, kind, filename):
        if filename == "blended_forecast_probabilities.csv":
            tables_read.append(job_id)
        return read_text(self, job_id, kind, filename)

    monkeypatch.setattr(storage, "read_result_text", counting)
    for _ in range(2):
        detail = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()
        shown = (await client.get(f"/workspaces/{wid}/summary", headers=as_new_user)).json()

    [forecast] = [job for job in detail["jobs"] if job["id"] == forecast_id]
    assert forecast["headline"]["first_issue_date"] == "2026-05-04"
    assert shown["latest_forecast"]["last_issue_date"] == "2026-07-01"
    assert shown["latest_forecast"]["issue_dates"] == 2
    assert tables_read == [forecast_id]


@pytest.mark.asyncio
async def test_another_users_workspace_summary_is_not_found(client, as_new_user) -> None:
    response = await client.post("/workspaces", headers=as_new_user, json={"name": "Mine"})
    wid = response.json()["id"]
    other = {"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}

    assert (await client.get(f"/workspaces/{wid}/summary", headers=other)).status_code == 404


def test_a_raw_forecast_is_dated_by_every_issue_date_its_plan_rolls_out() -> None:
    fuxi = ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
    aifs2 = ForecastModel.parse({"id": "aifs2", "earth2studio_class": "AIFS2", "env": "aifs2"})
    plan = plan_season(
        {
            "fuxi": (fuxi, ArchiveLayout.parse({"init_days": "0,3"})),
            "aifs2": (aifs2, ArchiveLayout.parse({"init_days": "1"})),
        },
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=date(2020, 5, 12),
    )

    assert summary.planned_issue_dates({"season_plan": plan.to_dict()}) == summary.IssueDates(
        first=date(2020, 5, 4), last=date(2020, 5, 12), count=5
    )
    assert summary.planned_issue_dates({}) == summary.NO_ISSUE_DATES


def test_a_run_names_only_the_models_it_uses_by_their_archive_names() -> None:
    names = {"src-aifs": "AIFS v2 (renamed)", "src-gc": "Graphcast 0.25", "src-fuxi": "FuXi"}
    blended = {
        "blend_config_snapshot": {
            "model_names": ["graphcast_0_25", "aifs_v2", "fuxi"],
            "model_source_ids": ["src-gc", "src-aifs", "src-fuxi"],
        },
        "forecast_model_ids": ["aifs_v2", "graphcast_0_25"],
    }
    raw = {"model_source_ids": ["src-fuxi"], "forecast_model_ids": ["fuxi"]}

    def models(config: dict) -> list[str]:
        return workspace_display.job_models(workspace_display.ModelIds.of(config), names)

    assert models(blended) == ["AIFS v2 (renamed)", "Graphcast 0.25"]
    assert models(raw) == ["FuXi"]
    assert models({"model_name": "fuxi"}) == []


def test_a_forecast_whose_archives_are_gone_goes_by_its_planned_live_models() -> None:
    fuxi = ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
    plan = plan_season(
        {"fuxi_archive": (fuxi, ArchiveLayout.parse({"init_days": "0"}))},
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=date(2020, 5, 12),
    )
    config = {"model_source_ids": ["gone"], "season_plan": plan.to_dict()}

    ids = workspace_display.ModelIds.of(config)
    assert ids.all() == ["gone", "fuxi"]
    assert workspace_display.job_models(ids, {"fuxi": "FuXi"}) == ["FuXi"]


@pytest.mark.asyncio
async def test_listed_forecasts_name_their_archives_and_packaged_models(
    client, as_new_user, user_id
) -> None:
    from ai_almanac.server.services import workspaces
    from tests.helpers.records import seed_source

    response = await client.post("/workspaces", headers=as_new_user, json={"name": "Monsoon"})
    wid = response.json()["id"]
    archive = await seed_source("model", "AIFS v2")
    global_id = insert_job(
        user_id,
        {"model_source_ids": [archive, "aifs2"], "extent": "global"},
        job_type="forecast",
    )
    study_area = {"level": "adm1", "units": ["Kerala", "Karnataka"], "iso": "IND"}
    area_id = insert_job(
        user_id, {"model_source_ids": [archive], "extent": study_area}, job_type="forecast"
    )
    for job_id in (global_id, area_id):
        await workspaces.link_job(wid, job_id)

    detail = (await client.get(f"/workspaces/{wid}", headers=as_new_user)).json()

    listed = {job["id"]: job for job in detail["jobs"]}
    assert listed[global_id]["models"] == ["AIFS v2", "AIFS2"]
    assert listed[global_id]["area_of_interest"] == ["Global"]
    assert listed[area_id]["area_of_interest"] == ["Kerala", "Karnataka"]
