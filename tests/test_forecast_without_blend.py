"""Forecasting with model archives alone, no blend: planning, cost checks,
the workload that skips scoring, and re-issuing from a workspace."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from ai_almanac.server.db import get_db
from ai_almanac.server.services import (
    forecast_checks,
    job_submission,
    trajectory_sets,
)
from ai_almanac.server.services.forecast_pipeline import SeasonPlan, season_output_name
from ai_almanac.server.services.job_submission import ForecastCreate, ForecastParams
from ai_almanac.server.services.ledger import Attribution
from ai_almanac.server.services.seasons import SeasonWindow
from ai_almanac.server.tables import jobs
from tests.helpers.forecasts import FakeRunner, live_model_archive
from tests.helpers.records import seed_source

FORECASTS_APP = Path(__file__).parents[1] / "modal" / "forecasts_app.py"


@pytest.fixture
def _stub_runner(monkeypatch):
    monkeypatch.setattr(job_submission, "get_job_runner", FakeRunner)


@pytest.fixture
def forecasts_app(monkeypatch):
    import importlib.util
    import sys

    monkeypatch.delitem(sys.modules, "forecast_pipeline", raising=False)
    spec = importlib.util.spec_from_file_location("almanac_forecasts_app", FORECASTS_APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("forecast_pipeline", None)


async def _saved_config(job_id: str) -> dict:
    async with get_db() as conn:
        saved = (
            await conn.execute(sa.select(jobs.c.config_json).where(jobs.c.id == job_id))
        ).scalar_one()
    return json.loads(saved)


def test_a_forecast_names_a_blend_or_models_but_not_both():
    with pytest.raises(ValidationError, match="exactly one of blend_id"):
        ForecastCreate(blend_id="b1", models=["s1"])
    with pytest.raises(ValidationError, match="exactly one of blend_id"):
        ForecastCreate()
    with pytest.raises(ValidationError, match="same data source twice"):
        ForecastCreate(models=["s1", "s1"])


def test_a_forecast_from_models_says_where_it_covers_and_a_blend_does_not():
    with pytest.raises(ValidationError, match="Choose your study area or Global"):
        ForecastCreate(models=["s1"])
    with pytest.raises(ValidationError, match="takes no extent"):
        ForecastCreate(blend_id="b1", params=ForecastParams(extent="global"))
    box = {"lat_min": 3, "lat_max": 15, "lon_min": 33, "lon_max": 48}
    assert ForecastCreate(models=["s1"], params=ForecastParams(extent=box)).params.extent


def test_a_listed_forecast_says_whether_it_comes_from_a_blend():
    def listed(config: dict):
        row = {
            "id": "f1",
            "status": "complete",
            "created_at": "2026-12-01T00:00:00Z",
            "config_json": json.dumps(config),
        }
        return job_submission.forecast_row_to_out(row, None)

    assert listed({"blend_id": "b1"}).blended
    assert not listed({"forecast_model_ids": ["aifs"]}).blended


def test_an_area_narrower_than_two_model_cells_is_widened_about_its_centre():
    from ai_almanac.server.services.forecast_pipeline import Bounds

    widened = job_submission.croppable_bounds(Bounds(9.0, 9.5, 38.0, 38.2))

    assert widened == Bounds(8.25, 10.25, 37.1, 39.1)
    at_pole = job_submission.croppable_bounds(Bounds(89.5, 90.0, 0.0, 10.0))
    assert (at_pole.lat_min, at_pole.lat_max) == (88.0, 90.0)


@pytest.mark.asyncio
async def test_a_forecast_from_models_refuses_an_area_mixing_longitude_conventions(
    user_id, _stub_runner
):
    from fastapi import HTTPException

    source_id = await live_model_archive()
    box = {"lat_min": 0, "lat_max": 10, "lon_min": -10, "lon_max": 200}

    with pytest.raises(HTTPException) as refused:
        await job_submission.create_forecast_for_user(
            ForecastCreate(models=[source_id], params=ForecastParams(extent=box)),
            user_id,
            attribution=Attribution.by_user(user_id),
        )

    assert refused.value.status_code == 422
    assert "-180 to 180 or within 0 to 360" in refused.value.detail


@pytest.mark.asyncio
async def test_a_forecast_from_models_saved_before_extents_replays_on_its_archives_area(
    user_id, _stub_runner, monkeypatch
):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 11, 5))
    archive_area = {"lat_min": 5.0, "lat_max": 38.0, "lon_min": 68.0, "lon_max": 98.0}
    source_id = await seed_source(
        "model",
        "FuXi India 0.25",
        "gs://data/models/fuxi",
        grid_step=0.25,
        extra_metadata={"forecast_model_id": "fuxi", "spatial_bounds": archive_area},
    )
    saved = {"model_source_ids": [source_id], "season_year": 2026, "season": {"name": "Kiremt"}}

    forecast = await job_submission.create_forecast_for_user(
        job_submission.saved_forecast_request(saved, None),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    (run,) = SeasonPlan.parse((await _saved_config(forecast.id))["season_plan"]).runs
    assert run.extent.to_dict() == archive_area


@pytest.mark.asyncio
async def test_a_raw_forecast_plans_its_models_season_and_records_no_blend(
    user_id, _stub_runner, monkeypatch
):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 11, 5))
    source_id = await live_model_archive()

    forecast = await job_submission.create_forecast_for_user(
        ForecastCreate(
            models=[source_id],
            params=ForecastParams(extent="global"),
            season_year=2026,
            season=SeasonWindow(name="Kiremt", last_issue_date="07-15"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    config = await _saved_config(forecast.id)
    assert config["blend_id"] is None and config["blend_config_snapshot"] is None
    assert config["model_source_ids"] == [source_id]
    assert forecast.blend_id == ""
    plan = SeasonPlan.parse(config["season_plan"])
    (run,) = plan.runs
    assert (plan.season, run.member, run.model.registry_id) == (2026, "fuxi_india_0_25", "fuxi")
    assert run.issue_dates[-1] == date(2026, 7, 13)


@pytest.mark.asyncio
async def test_a_raw_forecast_of_an_ended_season_is_refused_unless_asked_for_by_year(
    user_id, _stub_runner, monkeypatch
):
    from fastapi import HTTPException

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 11, 5))
    source_id = await live_model_archive()

    with pytest.raises(HTTPException) as refused:
        await job_submission.build_forecast_job(
            ForecastCreate(models=[source_id], params=ForecastParams(extent="global")), user_id
        )

    assert refused.value.status_code == 409
    assert "ended on 31 July 2026; the next season starts on 1 May 2027" in (refused.value.detail)


@pytest.mark.asyncio
async def test_a_raw_forecast_refuses_a_model_with_no_live_model(user_id, _stub_runner):
    from fastapi import HTTPException

    unlinked = await seed_source("model", "Old archive", "gs://data/models/old", grid_step=0.25)

    with pytest.raises(HTTPException) as refused:
        await job_submission.build_forecast_job(
            ForecastCreate(models=[unlinked], params=ForecastParams(extent="global")), user_id
        )

    assert refused.value.status_code == 400
    assert refused.value.detail.startswith("These models cannot run as a live forecast.")


@pytest.mark.asyncio
async def test_check_forecast_reports_a_cold_season_then_a_cached_one(user_id, monkeypatch):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()
    request = ForecastCreate(models=[source_id], params=ForecastParams(extent="global"))

    cold = await forecast_checks.check_forecast(request, user_id)

    assert cold["can_run"] is True and cold["needs_gpu"] is True
    assert cold["season"]["phase"] == "in_season"
    (model,) = cold["models"]
    assert model["live_model"] == "fuxi" and model["season_cache_ready"] is False
    assert len(model["issue_dates_missing"]) == model["issue_dates_planned"] > 0
    assert model["gpu_estimate"]["gpu_minutes"] > 0

    async with get_db() as conn:
        cached = await trajectory_sets.create_or_get_set(
            conn,
            model_id="fuxi_india_0_25",
            model_name="fuxi_india_0_25",
            init_source="gfs",
            season="2026",
            triggered_by_user_id=user_id,
            storage_prefix="season-forecasts",
        )
        await trajectory_sets.mark_dates_covered(conn, cached["id"], model["issue_dates_missing"])
        await trajectory_sets.set_status(conn, cached["id"], "complete")

    warm = await forecast_checks.check_forecast(request, user_id)

    assert warm["needs_gpu"] is False
    (model,) = warm["models"]
    assert model["season_cache_ready"] is True and model["issue_dates_missing"] == []
    assert model["gpu_estimate"]["gpu_minutes"] == 0


@pytest.mark.asyncio
async def test_check_forecast_before_the_season_says_when_it_starts(user_id, monkeypatch):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 4, 1))
    source_id = await live_model_archive()

    checked = await forecast_checks.check_forecast(
        ForecastCreate(models=[source_id], params=ForecastParams(extent="global")), user_id
    )

    assert checked["can_run"] is False
    assert "first issue date is 1 May 2026" in checked["reason"]
    assert checked["models"] == [{"model": "fuxi_india_0_25", "live_model": "fuxi"}]


@pytest.mark.asyncio
async def test_check_forecast_starts_where_a_models_init_data_does(user_id, monkeypatch):
    from ai_almanac.server.services.job_submission import ForecastParams

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await seed_source(
        "model",
        "AIFS2 India 0.25",
        "gs://data/models/aifs2",
        grid_step=0.25,
        extra_metadata={"forecast_model_id": "aifs2", "init_days": "0,3"},
    )

    checked = await forecast_checks.check_forecast(
        ForecastCreate(
            models=[source_id], params=ForecastParams(init_source="ifs", extent="global")
        ),
        user_id,
    )

    assert checked["can_run"] is True
    assert checked["starts_for_init_data"] == {"model": "AIFS2", "date": "2026-05-13"}

    earlier = await forecast_checks.check_forecast(
        ForecastCreate(
            models=[source_id],
            params=ForecastParams(
                extent="global", init_source="ifs", first_issue_date=date(2026, 5, 4)
            ),
        ),
        user_id,
    )

    assert earlier["can_run"] is False
    assert "AIFS2 can't start from IFS (ECMWF) data before 13 May 2026" in earlier["reason"]


@pytest.mark.asyncio
async def test_a_forecasts_issue_dates_are_kept_when_it_is_updated(
    user_id, _stub_runner, monkeypatch
):
    from ai_almanac.server.services.job_submission import ForecastParams

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()
    first, last = date(2026, 5, 10), date(2026, 6, 1)

    forecast = await job_submission.create_forecast_for_user(
        ForecastCreate(
            models=[source_id],
            params=ForecastParams(extent="global", first_issue_date=first, last_issue_date=last),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    config = await _saved_config(forecast.id)
    (run,) = SeasonPlan.parse(config["season_plan"]).runs
    assert first <= run.issue_dates[0] and run.issue_dates[-1] <= last
    replayed = job_submission.saved_forecast_request(config, run_id=None).params
    assert (replayed.first_issue_date, replayed.last_issue_date) == (first, last)


@pytest.mark.asyncio
async def test_a_forecast_with_issue_dates_stays_on_their_season_when_updated_a_year_on(
    user_id, _stub_runner, monkeypatch
):
    from ai_almanac.server.services.job_submission import ForecastParams

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()
    forecast = await job_submission.create_forecast_for_user(
        ForecastCreate(
            models=[source_id],
            params=ForecastParams(extent="global", first_issue_date=date(2026, 5, 10)),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    config = await _saved_config(forecast.id)

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2027, 6, 15))
    replayed = job_submission.saved_forecast_request(config, run_id=None)
    job = await job_submission.build_forecast_job(replayed, user_id)

    assert replayed.season_year == 2026
    assert job.plan.season == 2026
    assert min(job.plan.runs[0].issue_dates) >= date(2026, 5, 10)


@pytest.mark.asyncio
async def test_the_check_route_says_what_a_forecast_would_run(
    client, as_new_user, user_id, monkeypatch
):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()

    checked = await client.post(
        "/forecasts/check",
        json={"models": [source_id], "params": {"extent": "global"}},
        headers=as_new_user,
    )
    backwards = await client.post(
        "/forecasts/check",
        json={
            "models": [source_id],
            "params": {
                "extent": "global",
                "first_issue_date": "2026-06-02",
                "last_issue_date": "2026-06-01",
            },
        },
        headers=as_new_user,
    )

    assert checked.status_code == 200
    body = checked.json()
    assert body["can_run"] is True and body["season"]["first_issue_date"] == "2026-05-01"
    assert backwards.status_code == 422


def _run_local_raw_forecast(monkeypatch, tmp_path, season):
    """Run a local raw forecast whose rollout writes ``season``: (its output
    dir, the derived objects it wrote, the scoring calls it made)."""
    from ai_almanac.server.services import job_workload

    plan = SeasonPlan.parse(
        {
            "season": 2026,
            "init_source": "gfs",
            "lead_day": 45,
            "runs": [
                {
                    "member": "aifs",
                    "model": {"id": "aifs2", "earth2studio_class": "AIFS2", "env": "aifs2"},
                    "unit_cvt": 1.0,
                    "spatial_bounds": None,
                    "issue_dates": ["2026-05-04"],
                }
            ],
        }
    )
    config = {"job_type": "forecast", "blend_config_snapshot": None, "season_plan": plan.to_dict()}
    output_dir = tmp_path / "job" / "output"
    output_dir.mkdir(parents=True)
    derived: list[str] = []
    monkeypatch.setattr(
        job_workload,
        "get_storage",
        type(
            "S",
            (),
            {
                "is_local": True,
                "job_output_uri": lambda _, j: (output_dir, None),
                "write_derived": lambda _, job, name, data: derived.append(name),
            },
        ),
    )

    def fake_inference(cmd, env=None, environment="base"):
        staging = Path(cmd[cmd.index("--staging-dir") + 1])
        staging.mkdir(parents=True, exist_ok=True)
        season.to_netcdf(staging / "aifs.nc", engine="h5netcdf")

    scored: list = []
    monkeypatch.setattr(job_workload, "forecast_pixi_run", fake_inference)
    monkeypatch.setattr(job_workload, "blending_pixi_run", lambda *a, **k: scored.append(a))
    monkeypatch.setattr(job_workload, "_stream_process", lambda process: None)
    monkeypatch.setattr(job_workload, "_mark_trajectory_coverage", lambda config: None)

    job_workload._run_forecast("job", config)
    return output_dir, derived, scored


def test_a_local_raw_forecast_publishes_each_season_without_scoring(monkeypatch, tmp_path):
    output_dir, derived, scored = _run_local_raw_forecast(
        monkeypatch, tmp_path, _one_issue_season()
    )

    assert scored == []
    assert (output_dir / season_output_name("aifs")).is_file()
    assert derived[-1] == "maps/v1/raw/aifs/zarr.json"  # its map is built, root last


def test_a_local_season_that_cannot_be_mapped_is_still_published(monkeypatch, tmp_path):
    import xarray as xr

    off_grid = _one_issue_season().assign_coords(lon=[10.0, 13.7])
    off_grid = xr.concat([off_grid, off_grid.assign_coords(lon=[14.1, 20.0])], dim="lon")

    output_dir, derived, _ = _run_local_raw_forecast(monkeypatch, tmp_path, off_grid)

    assert (output_dir / season_output_name("aifs")).is_file()
    assert derived == []


def _one_issue_season():
    import numpy as np
    import xarray as xr

    return xr.Dataset(
        {"tp": (("time", "day", "lat", "lon"), np.ones((1, 2, 2, 2), dtype="float32"))},
        coords={
            "time": np.array(["2026-05-04"], dtype="datetime64[ns]"),
            "day": [0, 1],
            "lat": [1.0, 2.0],
            "lon": [10.0, 11.0],
        },
    )


def test_a_modal_raw_forecast_uploads_each_season_without_scoring(forecasts_app, monkeypatch):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    plan = pipeline.plan_season(
        {
            "fuxi": (
                pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"}),
                pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
            )
        },
        season=2026,
        season_start_month_day="05-01",
        init_source="gfs",
        today=date(2026, 5, 12),
    )
    published: list = []
    monkeypatch.setattr(forecasts_app, "_write_gcp_credentials_from_secret", lambda: None)
    monkeypatch.setattr("google.cloud.storage.Client", object)
    monkeypatch.setattr(forecasts_app, "_upload_run_log_to_gcs", lambda *a: None)
    monkeypatch.setattr(
        forecasts_app, "_publish_seasons", lambda *a: published.append(a[3]) or {"fuxi": None}
    )
    monkeypatch.setattr(
        forecasts_app.modal.Function,
        "from_name",
        lambda *a: pytest.fail("a raw forecast must not be scored"),
    )

    forecasts_app.run_forecast.local(
        "job-raw", {"blend_config_snapshot": None, "season_plan": plan.to_dict()}, "bucket"
    )

    assert published == ["bucket"]  # each season is published into the job's bucket


@pytest.mark.asyncio
async def test_a_saved_forecast_whose_model_now_needs_ifs_says_to_create_a_new_one(
    user_id, _stub_runner, monkeypatch
):
    from fastapi import HTTPException

    from tests.helpers.records import link_forecast_model

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()
    forecast = await job_submission.create_forecast_for_user(
        ForecastCreate(models=[source_id], params=ForecastParams(extent="global")),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    await link_forecast_model(source_id, "aifs2")

    with pytest.raises(HTTPException) as refused:
        await job_submission.refresh_forecast_for_user(
            forecast.id, user_id, attribution=Attribution.by_user(user_id)
        )

    assert refused.value.status_code == 409
    assert refused.value.detail == (
        "This forecast can't be updated: AIFS2 can't start from GFS (NOAA) data, "
        "which lacks fields its model needs. Create a new forecast that starts from IFS (ECMWF)."
    )


@pytest.mark.asyncio
async def test_a_saved_forecast_whose_model_cant_start_this_season_says_to_leave_it_out(
    user_id, _stub_runner, monkeypatch
):
    from fastapi import HTTPException

    from ai_almanac.server.services.job_submission import ForecastParams
    from tests.helpers.records import link_forecast_model

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))
    source_id = await live_model_archive()
    forecast = await job_submission.create_forecast_for_user(
        ForecastCreate(
            models=[source_id],
            params=ForecastParams(
                extent="global", init_source="ifs", first_issue_date=date(2026, 5, 4)
            ),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    await link_forecast_model(source_id, "aifs2")

    with pytest.raises(HTTPException) as refused:
        await job_submission.refresh_forecast_for_user(
            forecast.id, user_id, attribution=Attribution.by_user(user_id)
        )

    assert refused.value.status_code == 409
    assert refused.value.detail.startswith(
        "This forecast can't be updated: AIFS2 can't start from IFS (ECMWF) data before 13 May 2026"
    )
    assert refused.value.detail.endswith("Create a new one without AIFS2.")


@pytest.mark.asyncio
async def test_a_raw_forecast_over_a_winter_plans_issue_dates_across_the_new_year(
    client, as_new_user, user_id, _stub_runner, monkeypatch
):
    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2027, 1, 15))
    source_id = await live_model_archive()
    winter = {"name": "Winter", "starts": "12-01", "ends": "02-28"}

    made = await client.post(
        "/forecasts",
        headers=as_new_user,
        json={"models": [source_id], "params": {"extent": "global"}, "season": winter},
    )

    assert made.status_code == 201, made.text
    config = await _saved_config(made.json()["id"])
    assert config["season_window"] == winter
    plan = SeasonPlan.parse(config["season_plan"])
    (run,) = plan.runs
    assert plan.season == 2026
    assert date(2026, 12, 1) <= run.issue_dates[0] < date(2027, 1, 1)
    assert date(2027, 1, 1) <= run.issue_dates[-1] <= date(2027, 1, 15)
