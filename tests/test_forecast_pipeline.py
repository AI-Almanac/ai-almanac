from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_almanac.server.services.forecast_pipeline import (
    ArchiveLayout,
    Bounds,
    EnsembleSpec,
    ForecastModel,
    GlobalGrid,
    ModelRun,
    PlanError,
    SeasonPlan,
    TrajectoryKey,
    ensemble_config,
    plan_season,
    season_issue_dates,
)
from tests.helpers.files import mark_trajectory_stored

FUXI = ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
AIFS2 = ForecastModel.parse({"id": "aifs2", "earth2studio_class": "AIFS2", "env": "aifs2"})
END_OF_2020 = dt.date(2020, 12, 31)


def _plan(members: dict, *, today=END_OF_2020, **overrides) -> SeasonPlan:
    return plan_season(
        members,
        season=today.year,
        season_start_month_day=overrides.pop("season_start_month_day", "05-01"),
        init_source=overrides.pop("init_source", "gfs"),
        today=today,
        **overrides,
    )


def test_every_member_rolls_out_on_the_union_of_archive_calendars():
    # FuXi and AIFS-single-v2 archives were built on different calendars; the
    # blend inner-joins on issue date, so each must roll out on the other's too.
    plan = _plan(
        {
            "fuxi": (FUXI, ArchiveLayout.parse({"init_month_days": ["05-02", "05-09", "05-13"]})),
            "aifs_single_v2": (
                AIFS2,
                ArchiveLayout.parse({"init_month_days": ["05-01", "05-09"]}),
            ),
        }
    )

    union = tuple(dt.date(2020, 5, day) for day in (1, 2, 9, 13))
    assert plan.run("fuxi").issue_dates == union
    assert plan.run("aifs_single_v2").issue_dates == union


def test_members_keep_their_weekdays_when_no_archive_has_a_calendar():
    plan = _plan(
        {
            "fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0,3"})),
            "aifs2": (AIFS2, ArchiveLayout.parse({"init_days": "1"})),
        },
        today=dt.date(2020, 5, 12),
    )

    assert plan.run("fuxi").issue_dates == (
        dt.date(2020, 5, 4),
        dt.date(2020, 5, 7),
        dt.date(2020, 5, 11),
    )
    assert plan.run("aifs2").issue_dates == (dt.date(2020, 5, 5), dt.date(2020, 5, 12))


def test_plan_covers_the_season_up_to_today_and_trims_to_the_latest_dates():
    plan = _plan(
        {"fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0,3"}))},
        today=dt.date(2020, 5, 12),
        max_issue_dates=2,
    )

    assert plan.run("fuxi").issue_dates == (dt.date(2020, 5, 7), dt.date(2020, 5, 11))
    assert plan.covered_dates() == {"fuxi": ["2020-05-07", "2020-05-11"]}


@pytest.mark.parametrize("max_issue_dates", [0, -1])
def test_plan_refuses_a_trim_that_keeps_no_dates(max_issue_dates):
    with pytest.raises(PlanError, match="max_issue_dates must be at least 1"):
        _plan(
            {"fuxi": (FUXI, ArchiveLayout.parse({}))},
            today=dt.date(2020, 5, 12),
            max_issue_dates=max_issue_dates,
        )


def test_plan_refuses_a_season_that_has_no_issue_dates_yet():
    with pytest.raises(PlanError, match="No issue dates for fuxi"):
        _plan(
            {"fuxi": (FUXI, ArchiveLayout.parse({}))},
            today=dt.date(2020, 4, 20),
        )


@pytest.mark.parametrize(
    ("season_start", "today"), [("13-01", END_OF_2020), ("02-29", dt.date(2021, 12, 31))]
)
def test_plan_refuses_a_season_start_that_is_not_a_date(season_start, today):
    with pytest.raises(PlanError, match="season start"):
        _plan(
            {"fuxi": (FUXI, ArchiveLayout.parse({}))},
            today=today,
            season_start_month_day=season_start,
        )


def test_plan_reads_back_unchanged_from_the_job_config():
    ensemble_model = ForecastModel.parse(
        {"id": "aifsens", "earth2studio_class": "AIFSENS", "ensemble": True, "nensemble": 4}
    )
    bounds = {"lat_min": 3, "lat_max": 15, "lon_min": 33, "lon_max": 48}
    plan = _plan(
        {
            "aifsens": (ensemble_model, ArchiveLayout.parse({"spatial_bounds": bounds})),
            "fuxi": (FUXI, ArchiveLayout.parse({"unit_cvt": "1000"})),
        },
        init_source="ifs",
        lead_day=2,
    )

    stored = json.loads(json.dumps(plan.to_dict()))

    assert SeasonPlan.parse(stored) == plan
    assert plan.run("aifsens").model.ensemble == EnsembleSpec(members=4, batch_size=1)
    assert plan.run("aifsens").extent == Bounds(3.0, 15.0, 33.0, 48.0)


def test_plan_keys_trajectories_by_the_registry_model_not_the_member():
    plan = _plan({"aifs_v2_india_0_25": (AIFS2, ArchiveLayout.parse({}))})

    assert plan.key(plan.run("aifs_v2_india_0_25")) == TrajectoryKey("aifs2", "gfs")


def _stored_plan() -> dict:
    return _plan({"fuxi": (FUXI, ArchiveLayout.parse({}))}).to_dict()


@pytest.mark.parametrize(
    ("corrupt", "message"),
    [
        (lambda raw: raw.pop("runs"), "Malformed season plan"),
        (lambda raw: raw["runs"][0].update(issue_dates=["not-a-date"]), "Malformed"),
        (lambda raw: raw["runs"][0].update(issue_dates=[]), "No issue dates for fuxi"),
        (lambda raw: raw.update(init_source="era5"), "Unknown init source"),
        (lambda raw: raw.update(lead_day=0), "lead_day"),
        (lambda raw: raw["runs"].append(raw["runs"][0]), "member twice"),
        (lambda raw: raw["runs"][0]["model"].pop("earth2studio_class"), "missing"),
        (lambda raw: raw["runs"][0].update(member="../../etc"), "plain identifier"),
        (lambda raw: raw["runs"][0].update(member=".."), "plain identifier"),
        (lambda raw: raw["runs"][0]["model"].update(id="../fuxi"), "plain identifier"),
        (lambda raw: raw["runs"][0].update(unit_cvt=float("nan")), "unit_cvt must be finite"),
    ],
)
def test_a_corrupt_plan_is_refused_with_what_is_wrong(corrupt, message):
    raw = _stored_plan()
    corrupt(raw)

    with pytest.raises(PlanError, match=message):
        SeasonPlan.parse(raw)


@pytest.mark.parametrize(
    "settings",
    [
        {"nensemble": "eight"},
        {"nensemble": -1},
        {"nensemble": 0},
        {"nensemble_batch": -2},
        {"nensemble_batch": 0},
    ],
)
def test_a_registry_model_with_unusable_ensemble_settings_is_refused(settings):
    entry = {"id": "aifsens", "earth2studio_class": "AIFSENS", "ensemble": True, **settings}

    with pytest.raises(PlanError, match="unusable settings"):
        ForecastModel.parse(entry)


def test_a_job_without_a_plan_is_refused():
    with pytest.raises(PlanError, match="no season plan"):
        SeasonPlan.parse(None)


@pytest.mark.parametrize(
    "metadata",
    [
        {"init_days": "0,9"},
        {"init_days": "mon,thu"},
        {"init_month_days": ["13-01"]},
        {"spatial_bounds": {"lat_min": "north", "lat_max": 1, "lon_min": 0, "lon_max": 1}},
        {"spatial_bounds": {"lat_min": 3, "lat_max": 15}},
    ],
)
def test_archive_layout_refuses_unusable_metadata(metadata):
    with pytest.raises(PlanError):
        ArchiveLayout.parse(metadata)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ({"id": "aifs"}, None),
        ({"id": "aifs", "ensemble": False}, None),
        ({"id": "aifsens", "ensemble": True}, EnsembleSpec(members=8, batch_size=1)),
        # batch_size never exceeds the member count.
        (
            {"id": "x", "ensemble": True, "nensemble": 2, "nensemble_batch": 16},
            EnsembleSpec(members=2, batch_size=2),
        ),
    ],
)
def test_ensemble_config(model: dict, expected: EnsembleSpec | None):
    assert ensemble_config(model) == expected


def test_season_issue_dates_matches_weekday_cadence():
    dates = season_issue_dates("05-01", init_weekdays=[0, 3], year=2020, today=END_OF_2020)

    assert dates[:3] == [dt.date(2020, 5, 4), dt.date(2020, 5, 7), dt.date(2020, 5, 11)]
    assert all(d.weekday() in (0, 3) for d in dates)
    assert dates[-1] == dt.date(2020, 12, 31)


def test_a_plan_made_after_the_season_ends_stops_at_its_last_issue_date():
    plan = _plan(
        {"fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0,3"}))}, last_issue_month_day="07-31"
    )

    dates = plan.run("fuxi").issue_dates
    assert dates[0] == dt.date(2020, 5, 4)
    assert dates[-1] == dt.date(2020, 7, 30)


def test_a_plan_made_mid_season_still_stops_at_today():
    plan = _plan(
        {"fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0,3"}))},
        today=dt.date(2020, 6, 2),
        last_issue_month_day="07-31",
    )

    assert plan.run("fuxi").issue_dates[-1] == dt.date(2020, 6, 1)


def test_a_rollout_estimate_splits_dates_the_way_the_rollout_does():
    from ai_almanac.server.services.forecast_pipeline import estimate_rollout

    deterministic = estimate_rollout(26, ensemble=False)
    ensemble = estimate_rollout(26, ensemble=True)

    assert (deterministic.containers, deterministic.gpu_minutes) == (7, 26 * 12)
    assert deterministic.wall_minutes == 4 * 12
    assert ensemble.containers == 26
    assert ensemble.wall_minutes == 3 * 90
    assert estimate_rollout(0, ensemble=False).gpu_minutes == 0


def test_season_issue_dates_stops_at_today():
    dates = season_issue_dates("05-01", init_weekdays=[0, 3], year=2020, today=dt.date(2020, 5, 8))

    assert dates == [dt.date(2020, 5, 4), dt.date(2020, 5, 7)]


def test_season_issue_dates_follows_calendar_schedule_over_weekday():
    # A calendar-anchored archive: Apr 1 2020 is a Wednesday and Apr 4 a
    # Saturday, so the weekday grid [0, 3] (Mon/Thu) would miss them entirely.
    # With a schedule present, the exact month-days win regardless of weekday.
    schedule = ["04-01", "04-04", "04-08", "05-02", "05-06"]
    dates = season_issue_dates(
        "01-01", init_weekdays=[0, 3], year=2020, schedule_month_days=schedule, today=END_OF_2020
    )
    assert dates == [
        dt.date(2020, 4, 1),
        dt.date(2020, 4, 4),
        dt.date(2020, 4, 8),
        dt.date(2020, 5, 2),
        dt.date(2020, 5, 6),
    ]


def test_season_issue_dates_schedule_respects_season_start_window():
    schedule = ["04-01", "04-04", "05-02", "05-06"]
    dates = season_issue_dates(
        "05-01", init_weekdays=[6], year=2020, schedule_month_days=schedule, today=END_OF_2020
    )
    assert dates == [dt.date(2020, 5, 2), dt.date(2020, 5, 6)]  # Apr dates trimmed


def test_season_issue_dates_schedule_skips_dates_absent_in_year():
    # 2021 is not a leap year, so 02-29 has no calendar date and is dropped.
    dates = season_issue_dates(
        "01-01",
        init_weekdays=[0],
        year=2021,
        schedule_month_days=["02-29", "03-01"],
        today=dt.date(2021, 12, 31),
    )
    assert dates == [dt.date(2021, 3, 1)]


def _trajectory():
    import numpy as np
    import xarray as xr

    return xr.DataArray(
        np.arange(24, dtype="float32").reshape(2, 3, 4),
        dims=("day", "lat", "lon"),
        coords={"day": [0, 1], "lat": [1.0, 2.0, 3.0], "lon": [10.0, 11.0, 12.0, 13.0]},
        name="tp",
    )


def _rainy_trajectory(issue_date: dt.date, days: int = 2):
    """A global-looking rain trajectory: mostly dry, a few heavy cells, and a
    different pattern for every issue date, the way a real rollout looks."""
    import numpy as np
    import xarray as xr

    rng = np.random.default_rng(issue_date.toordinal())
    rain = rng.gamma(0.3, 0.004, size=(days, 18, 36)).astype("float32")
    return xr.DataArray(
        rain,
        dims=("day", "lat", "lon"),
        coords={
            "day": list(range(days)),
            "lat": np.linspace(85.0, -85.0, 18),
            "lon": np.arange(0.0, 360.0, 10.0),
        },
        name="tp",
    )


def _drizzle_trajectory(issue_date: dt.date):
    """What AIFS2 started from zero-filled GFS fields produced: ~60 mm on day 1
    everywhere, deserts included."""
    trajectory = _rainy_trajectory(issue_date)
    return trajectory * 0 + 0.06


MAY_4, MAY_7, MAY_11 = dt.date(2026, 5, 4), dt.date(2026, 5, 7), dt.date(2026, 5, 11)
AIFS_GFS = TrajectoryKey("aifs", "gfs")
FUXI_GFS = TrajectoryKey("fuxi", "gfs")
_ETHIOPIA = {"lat_min": 3, "lat_max": 15, "lon_min": 33, "lon_max": 48}
FUXI_RUN = ModelRun("fuxi", FUXI, 1.0, GlobalGrid(), (MAY_4, MAY_7))


def test_stored_trajectory_reads_back_what_was_written(tmp_path):
    import xarray as xr

    from ai_almanac.server.services.forecast_pipeline import (
        read_stored_trajectory,
        write_stored_trajectory,
    )

    write_stored_trajectory(tmp_path, AIFS_GFS, MAY_4, _trajectory())

    xr.testing.assert_allclose(read_stored_trajectory(tmp_path, AIFS_GFS, MAY_4), _trajectory())


def test_unstored_issue_dates_lists_only_missing_dates_in_order(tmp_path):
    from ai_almanac.server.services.forecast_pipeline import unstored_issue_dates

    mark_trajectory_stored(tmp_path, AIFS_GFS, MAY_7)

    assert unstored_issue_dates(tmp_path, AIFS_GFS, [MAY_4, MAY_7, MAY_11]) == [MAY_4, MAY_11]


@pytest.mark.parametrize(
    "other",
    [
        TrajectoryKey("gencast", "gfs"),
        TrajectoryKey("aifs", "ifs"),
        # A short smoke-test horizon never reads as (or overwrites) a full one.
        TrajectoryKey("aifs", "gfs", lead_day=2),
    ],
)
def test_store_separates_models_init_sources_and_horizons(tmp_path, other):
    from ai_almanac.server.services.forecast_pipeline import stored_issue_dates

    mark_trajectory_stored(tmp_path, AIFS_GFS, MAY_4)

    assert stored_issue_dates(tmp_path, AIFS_GFS) == {MAY_4}
    assert stored_issue_dates(tmp_path, other) == set()


def test_store_misses_after_a_version_bump(tmp_path, monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    mark_trajectory_stored(tmp_path, FUXI_GFS, MAY_4)
    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == {MAY_4}
    monkeypatch.setattr(
        forecast_pipeline,
        "TRAJECTORY_CACHE_VERSION",
        forecast_pipeline.TRAJECTORY_CACHE_VERSION + 1,
    )

    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == set()


def test_trajectory_key_defaults_to_the_canonical_horizon_and_refuses_empty_ones():
    from ai_almanac.server.services.forecast_pipeline import CANONICAL_LEAD_DAY

    assert AIFS_GFS.lead_day == CANONICAL_LEAD_DAY
    with pytest.raises(ValueError, match="lead_day"):
        TrajectoryKey("aifs", "gfs", lead_day=0)


def test_store_ignores_in_flight_temp_files(tmp_path):
    from ai_almanac.server.services.forecast_pipeline import stored_issue_dates

    prefix = Path(AIFS_GFS.prefix(tmp_path))
    prefix.mkdir(parents=True)
    (prefix / ".2026-05-04.nc.abc123.tmp").write_bytes(b"partial")

    assert stored_issue_dates(tmp_path, AIFS_GFS) == set()


class _FakeModel:
    """Stands in for an earth2studio prognostic: two input lead times, like
    FuXi/GraphCast, so each init needs two data-source calls."""

    def input_coords(self):
        import numpy as np
        import xarray as xr

        lead_times = np.array([-6, 0], dtype="timedelta64[h]").astype("timedelta64[ns]")
        return xr.DataArray(
            np.empty((2, 2)),
            dims=("lead_time", "variable"),
            coords={"lead_time": lead_times, "variable": ["t2m", "tp06"]},
        )


class _RecordingSource:
    def __init__(self):
        import threading

        self.calls: list[tuple] = []
        self.called = threading.Condition()

    def __call__(self, time, variable):
        with self.called:
            self.calls.append((time[0], tuple(variable)))
            self.called.notify_all()
        return f"data@{time[0]}"

    def wait_for_call_at(self, when, timeout=5.0) -> bool:
        with self.called:
            return self.called.wait_for(
                lambda: any(t == when for t, _ in self.calls), timeout=timeout
            )


def _fake_rollout_env(monkeypatch, source, during_rollout=None):
    """Patch the GPU pieces of roll_out_issue_dates; the fake rollout fetches
    its init data the way earth2studio's workflows do (see init_requests)."""
    from ai_almanac.server.services import forecast_pipeline

    rolled_out: list[dt.date] = []

    def fake_trajectory(model, data, issue_date, *_args):
        for time, variable in forecast_pipeline.init_requests(model, issue_date):
            data(time, variable)
        if during_rollout:
            during_rollout(issue_date)
        rolled_out.append(issue_date)
        return _rainy_trajectory(issue_date)

    # Tiny trajectories need no process-wide collection after each simulated date.
    monkeypatch.setattr(forecast_pipeline, "gc", SimpleNamespace(collect=lambda: None))
    monkeypatch.setattr(forecast_pipeline, "load_model", lambda _cls: _FakeModel())
    monkeypatch.setattr(forecast_pipeline, "resolve_data_source", lambda _name: source)
    monkeypatch.setattr(forecast_pipeline, "_daily_precip_trajectory", fake_trajectory)
    return rolled_out


def test_roll_out_writes_every_date_to_the_store_fetching_each_init_once(
    tmp_path, monkeypatch, capsys
):
    from ai_almanac.server.services import forecast_pipeline

    source = _RecordingSource()
    rolled_out = _fake_rollout_env(monkeypatch, source)

    forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [MAY_4, MAY_7], tmp_path, tmp_path)

    assert rolled_out == [MAY_4, MAY_7]
    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == {MAY_4, MAY_7}
    assert len(source.calls) == 4  # 2 dates x 2 input lead times, no refetches
    assert "Prefetched init data served 2/2 issue date(s)" in capsys.readouterr().out


def test_roll_out_fetches_next_init_while_current_date_rolls_out(tmp_path, monkeypatch):
    import numpy as np

    from ai_almanac.server.services import forecast_pipeline

    source = _RecordingSource()
    prefetched_during: dict[dt.date, bool] = {}
    may_7_init = np.datetime64(MAY_7, "ns")

    def during_rollout(issue_date):
        if issue_date == MAY_4:
            prefetched_during[issue_date] = source.wait_for_call_at(may_7_init)

    _fake_rollout_env(monkeypatch, source, during_rollout)

    forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [MAY_4, MAY_7], tmp_path, tmp_path)

    assert prefetched_during == {MAY_4: True}


def test_roll_out_without_missing_dates_never_loads_the_model(tmp_path, monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    def fail(_cls):
        raise AssertionError("model loaded for a fully stored season")

    monkeypatch.setattr(forecast_pipeline, "load_model", fail)

    forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [], tmp_path, tmp_path)


def test_prefetching_source_fetches_unplanned_requests_directly():
    import numpy as np

    from ai_almanac.server.services.forecast_pipeline import PrefetchingSource

    inner = _RecordingSource()
    source = PrefetchingSource(inner)
    planned = [(np.array([np.datetime64(MAY_4, "ns")]), np.array(["t2m"]))]
    source.prefetch(planned)

    unplanned_time = np.array([np.datetime64(MAY_7, "ns")])
    fetched = source(unplanned_time, np.array(["t2m"]))
    # The planned request was never consumed, so discarding it reports it.
    discarded = source.discard(planned)
    source.close()

    assert fetched == f"data@{unplanned_time[0]}"
    assert discarded == 1


def test_short_horizon_rollout_runs_and_stores_only_that_horizon(tmp_path, monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    _fake_rollout_env(monkeypatch, _RecordingSource())
    horizons: list[int] = []
    rollout = forecast_pipeline._daily_precip_trajectory

    def recording_rollout(model, data, issue_date, max_lead_day, *args):
        horizons.append(max_lead_day)
        return rollout(model, data, issue_date, max_lead_day, *args)

    monkeypatch.setattr(forecast_pipeline, "_daily_precip_trajectory", recording_rollout)
    smoke_key = TrajectoryKey("fuxi", "gfs", lead_day=2)

    forecast_pipeline.roll_out_issue_dates(FUXI_RUN, smoke_key, [MAY_4], tmp_path, tmp_path)

    assert horizons == [2]
    assert forecast_pipeline.stored_issue_dates(tmp_path, smoke_key) == {MAY_4}
    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == set()


def test_gcs_store_sweep_lists_the_key_prefix_once_and_reads_dates_from_names(monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    listings: list[tuple[str, str]] = []

    class _Client:
        def list_blobs(self, bucket, prefix):
            listings.append((bucket, prefix))
            return [
                SimpleNamespace(name=f"{prefix}2026-05-04.nc"),
                SimpleNamespace(name=f"{prefix}2026-05-11.nc"),
                SimpleNamespace(name=f"{prefix}notes.txt"),
            ]

    monkeypatch.setattr(forecast_pipeline, "_gcs_client", lambda: _Client())

    missing = forecast_pipeline.unstored_issue_dates(
        "gs://data-bucket/season-forecasts/", FUXI_GFS, [MAY_4, MAY_7, MAY_11]
    )

    assert missing == [MAY_7]
    assert listings == [("data-bucket", "season-forecasts/fuxi/gfs/v2/lead45d/")]


def _assembled_tp(path: Path):
    import xarray as xr

    with xr.open_dataset(path) as ds:
        return ds["tp"].load()


def _store_season(store: Path, key: TrajectoryKey, dates) -> None:
    from ai_almanac.server.services.forecast_pipeline import write_stored_trajectory

    for issue_date in dates:
        write_stored_trajectory(store, key, issue_date, _rainy_trajectory(issue_date))


def test_season_assembly_crops_each_issue_date_to_the_region_and_scales_its_rain(tmp_path):
    import numpy as np

    from ai_almanac.server.services.forecast_pipeline import assemble_season_netcdf

    _store_season(tmp_path / "store", FUXI_GFS, (MAY_4, MAY_7))
    run = ModelRun("fuxi", FUXI, 2.0, Bounds(5.0, 15.0, 10.0, 20.0), (MAY_4, MAY_7))

    tp = _assembled_tp(
        assemble_season_netcdf(
            tmp_path / "store", FUXI_GFS, run, tmp_path / "scratch", tmp_path / "2026.nc"
        )
    )

    def cropped(issue_date):
        return _rainy_trajectory(issue_date).sel(lat=[15.0, 5.0], lon=[10.0, 20.0]).values

    assert [str(t)[:10] for t in tp["time"].values] == ["2026-05-04", "2026-05-07"]
    np.testing.assert_allclose(tp.sel(time="2026-05-04").values, 2 * cropped(MAY_4), rtol=1e-6)
    np.testing.assert_allclose(tp.sel(time="2026-05-07").values, 2 * cropped(MAY_7), rtol=1e-6)


@pytest.mark.parametrize("archive_units", [{"unit_cvt": 1}, {"unit_cvt": 1000}, {}])
def test_a_season_holds_millimetres_whatever_units_its_archive_was_uploaded_in(
    tmp_path, archive_units
):
    # Trajectories hold earth2studio's metres; the blend reads the season as mm
    # and the map draws it as mm, so the archive's own units must not leak in.
    import numpy as np

    from ai_almanac.server.services.forecast_pipeline import assemble_season_netcdf

    plan = plan_season(
        {"fuxi": (FUXI, ArchiveLayout.parse({"init_month_days": ["05-04"], **archive_units}))},
        season=2026,
        season_start_month_day="05-01",
        init_source="gfs",
        today=MAY_4,
    )
    run = plan.run("fuxi")
    _store_season(tmp_path / "store", FUXI_GFS, run.issue_dates)

    tp = _assembled_tp(
        assemble_season_netcdf(
            tmp_path / "store", FUXI_GFS, run, tmp_path / "scratch", tmp_path / "2026.nc"
        )
    )

    metres = _rainy_trajectory(MAY_4).values
    np.testing.assert_allclose(
        np.nansum(tp.sel(time="2026-05-04").values), 1000 * np.nansum(metres), rtol=1e-5
    )


def test_a_season_that_runs_into_the_next_year_is_assembled_and_mapped_across_both(tmp_path):
    import xarray as xr
    from ai_almanac_tools.maps.fields import raw_forecast_fields

    from ai_almanac.server.services.forecast_pipeline import assemble_season_netcdf

    plan = plan_season(
        {"fuxi": (FUXI, ArchiveLayout.parse({"init_month_days": ["12-04", "01-04", "03-04"]}))},
        season=2026,
        season_start_month_day="12-01",
        last_issue_month_day="02-28",
        init_source="gfs",
        today=dt.date(2027, 3, 10),
    )
    run = plan.run("fuxi")
    _store_season(tmp_path / "store", FUXI_GFS, run.issue_dates)

    season_path = assemble_season_netcdf(
        tmp_path / "store", FUXI_GFS, run, tmp_path / "scratch", tmp_path / "2026.nc"
    )
    with xr.open_dataset(season_path) as season:
        issue_days = raw_forecast_fields(season).issue_days

    winter = (dt.date(2026, 12, 4), dt.date(2027, 1, 4))
    assert run.issue_dates == winter
    epoch = dt.date(1970, 1, 1)
    assert list(issue_days) == [(day - epoch).days for day in winter]


def _global_0_360_trajectory():
    """A GFS-style trajectory, longitudes 0..359; each cell holds its own longitude."""
    import numpy as np
    import xarray as xr

    lon = np.arange(0.0, 360.0, 1.0)
    lat = np.array([10.0, 5.0, 0.0])
    return xr.DataArray(
        np.broadcast_to(lon, (2, lat.size, lon.size)).astype("float32"),
        dims=("day", "lat", "lon"),
        coords={"day": [0, 1], "lat": lat, "lon": lon},
        name="tp",
    )


def test_a_0_360_trajectory_crops_to_a_box_west_of_greenwich():
    from ai_almanac.server.services.forecast_pipeline import select_lat_lon_bounds

    cropped = select_lat_lon_bounds(_global_0_360_trajectory(), Bounds(0.0, 5.0, -80.0, -70.0))

    assert cropped["lon"].values.tolist() == list(range(-80, -69))
    assert cropped.isel(day=0, lat=0).values.tolist() == list(range(280, 291))
    assert cropped["lat"].values.tolist() == [5.0, 0.0]


def test_a_0_360_trajectory_cropped_to_a_box_across_greenwich_keeps_both_sides():
    from ai_almanac.server.services.forecast_pipeline import select_lat_lon_bounds

    cropped = select_lat_lon_bounds(_global_0_360_trajectory(), Bounds(0.0, 10.0, -3.0, 2.0))

    assert cropped["lon"].values.tolist() == [-3, -2, -1, 0, 1, 2]
    assert cropped.isel(day=0, lat=0).values.tolist() == [357, 358, 359, 0, 1, 2]


def test_a_global_season_slice_runs_west_to_east_from_minus_180():
    from ai_almanac.server.services.forecast_pipeline import season_slice

    run = ModelRun("fuxi", FUXI, 1.0, GlobalGrid(), (MAY_4,))
    sliced = season_slice(_global_0_360_trajectory(), MAY_4, run)

    assert sliced["lon"].values.tolist() == list(range(-180, 180))
    assert sliced.isel(day=0, lat=0).values.tolist() == [*range(180, 360), *range(0, 180)]


def test_a_plan_without_bounds_covers_the_globe_and_keeps_its_stored_shape():
    run = ModelRun("fuxi", FUXI, 1.0, GlobalGrid(), (MAY_4,))
    bounded = ModelRun("fuxi", FUXI, 1.0, Bounds(3.0, 15.0, 33.0, 48.0), (MAY_4,))

    assert run.to_dict()["spatial_bounds"] is None
    assert ModelRun.parse(run.to_dict()).extent == GlobalGrid()
    assert ModelRun.parse(bounded.to_dict()).extent == Bounds(3.0, 15.0, 33.0, 48.0)


def test_a_chosen_extent_replaces_every_archives_bounds():
    layout = ArchiveLayout.parse({"spatial_bounds": _ETHIOPIA})
    plan = plan_season(
        {"fuxi": (FUXI, layout)},
        season=2026,
        season_start_month_day="05-01",
        init_source="gfs",
        today=dt.date(2026, 5, 20),
        extent=GlobalGrid(),
    )

    assert plan.run("fuxi").extent == GlobalGrid()


def test_a_trajectory_with_no_cells_in_the_box_is_refused_rather_than_cropped_to_nothing():
    from ai_almanac.server.services.forecast_pipeline import select_lat_lon_bounds

    with pytest.raises(ValueError, match="selects no grid points along lon"):
        select_lat_lon_bounds(_trajectory(), Bounds(1.0, 3.0, -80.0, -70.0))


def test_season_assembly_from_gcs_holds_a_bounded_number_of_downloads(tmp_path, monkeypatch):
    import shutil

    from ai_almanac.server.services import forecast_pipeline

    dates = tuple(MAY_4 + dt.timedelta(days=7 * week) for week in range(6))
    local_store = tmp_path / "store"
    _store_season(local_store, FUXI_GFS, dates)
    held: list[int] = []

    class _Blob:
        def __init__(self, uri: str):
            self.source = uri.replace("gs://data-bucket/season-forecasts", str(local_store))

        def download_to_filename(self, filename: str) -> None:
            shutil.copy(self.source, filename)
            held.append(len(list(Path(filename).parent.glob("*.nc"))))

    monkeypatch.setattr(forecast_pipeline, "_gcs_blob", _Blob)
    monkeypatch.setattr(forecast_pipeline, "ASSEMBLY_DOWNLOADS", 2)
    run = ModelRun("fuxi", FUXI, 1.0, GlobalGrid(), dates)

    tp = _assembled_tp(
        forecast_pipeline.assemble_season_netcdf(
            "gs://data-bucket/season-forecasts",
            FUXI_GFS,
            run,
            tmp_path / "scratch",
            tmp_path / "2026.nc",
        )
    )

    assert tp.sizes["time"] == len(dates)
    assert len(held) == len(dates) and max(held) <= 2
    assert list((tmp_path / "scratch" / "downloads").iterdir()) == []


def test_roll_out_carries_on_without_prefetch_when_inputs_cannot_be_predicted(
    tmp_path, monkeypatch, capsys
):
    import numpy as np

    from ai_almanac.server.services import forecast_pipeline

    source = _RecordingSource()

    class _OpaqueModel:
        def input_coords(self):
            raise AttributeError("no lead_time coordinate")

    def rollout_fetching_one_input(model, data, issue_date, *_args):
        data(np.array([np.datetime64(issue_date, "ns")]), np.array(["t2m"]))
        return _rainy_trajectory(issue_date)

    monkeypatch.setattr(forecast_pipeline, "gc", SimpleNamespace(collect=lambda: None))
    monkeypatch.setattr(forecast_pipeline, "load_model", lambda _cls: _OpaqueModel())
    monkeypatch.setattr(forecast_pipeline, "resolve_data_source", lambda _name: source)
    monkeypatch.setattr(forecast_pipeline, "_daily_precip_trajectory", rollout_fetching_one_input)

    forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [MAY_4, MAY_7], tmp_path, tmp_path)

    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == {MAY_4, MAY_7}
    assert len(source.calls) == 2  # each date fetched directly, once
    assert "Not prefetching init data" in capsys.readouterr().out


def test_members_sharing_a_registry_model_share_one_set_of_store_dates():
    plan = _plan(
        {
            "aifs_v2_india": (AIFS2, ArchiveLayout.parse({"init_days": "0"})),
            "fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0"})),
            "aifs_v2_india_wide": (AIFS2, ArchiveLayout.parse({"init_days": "3"})),
        },
        today=dt.date(2020, 5, 12),
    )

    dates = plan.dates_by_key()

    # Weekday fallbacks differ, so the shared AIFS2 key needs both members' dates.
    assert dates[TrajectoryKey("aifs2", "gfs")] == (
        dt.date(2020, 5, 4),
        dt.date(2020, 5, 7),
        dt.date(2020, 5, 11),
    )
    assert dates[TrajectoryKey("fuxi", "gfs")] == (dt.date(2020, 5, 4), dt.date(2020, 5, 11))


def test_missing_dates_are_chunked_per_store_key():
    from ai_almanac.server.services.forecast_pipeline import RolloutChunk, chunk_rollouts

    plan = _plan(
        {
            "fuxi": (FUXI, ArchiveLayout.parse({})),
            "aifs_v2_india": (AIFS2, ArchiveLayout.parse({})),
        }
    )
    may = [dt.date(2020, 5, day) for day in (4, 7, 11, 14, 18)]

    chunks = chunk_rollouts(
        plan, {TrajectoryKey("fuxi", "gfs"): may, TrajectoryKey("aifs2", "gfs"): may[:1]}, 2
    )

    assert chunks == [
        RolloutChunk("fuxi", tuple(may[0:2])),
        RolloutChunk("fuxi", tuple(may[2:4])),
        RolloutChunk("fuxi", tuple(may[4:5])),
        RolloutChunk("aifs_v2_india", tuple(may[:1])),
    ]


def test_ensemble_models_roll_out_one_date_per_chunk():
    from ai_almanac.server.services.forecast_pipeline import chunk_rollouts

    ensemble = ForecastModel.parse(
        {"id": "aifsens", "earth2studio_class": "AIFSENS", "ensemble": True}
    )
    plan = _plan({"aifsens": (ensemble, ArchiveLayout.parse({}))})
    may = [dt.date(2020, 5, 4), dt.date(2020, 5, 7)]

    chunks = chunk_rollouts(plan, {TrajectoryKey("aifsens", "gfs"): may}, 4)

    assert [chunk.issue_dates for chunk in chunks] == [(may[0],), (may[1],)]


# --- Init sources a model can start from -----------------------------------

IFS_ONLY_AIFS2 = ForecastModel.parse(
    {"id": "aifs2", "earth2studio_class": "AIFS2", "env": "aifs2", "init_sources": ["ifs"]}
)


def test_a_model_that_cant_start_from_the_init_source_is_refused_by_name():
    members = {"aifs_v2_india": (IFS_ONLY_AIFS2, ArchiveLayout.parse({"init_days": "0"}))}

    with pytest.raises(
        PlanError, match=r"aifs_v2_india can't start from GFS \(NOAA\).*IFS \(ECMWF\)"
    ):
        _plan(members, init_source="gfs")
    assert _plan(members, init_source="ifs").run("aifs_v2_india").model == IFS_ONLY_AIFS2


def test_a_saved_plan_scores_the_same_as_one_saved_before_models_listed_init_sources():
    from ai_almanac.server.services.job_submission import scores_same_inputs

    plan = _plan(
        {"aifs2": (IFS_ONLY_AIFS2, ArchiveLayout.parse({"init_days": "0"}))}, init_source="ifs"
    )
    saved = plan.to_dict()
    before = json.loads(json.dumps(saved))
    for run in before["runs"]:
        run["model"].pop("init_sources", None)

    assert scores_same_inputs({"season_plan": saved}, {"season_plan": before})


@pytest.mark.parametrize("init_sources", [["era5"], []])
def test_a_model_listing_unusable_init_sources_is_refused(init_sources):
    with pytest.raises(PlanError, match="unusable init sources"):
        ForecastModel.parse(
            {"id": "aifs2", "earth2studio_class": "AIFS2", "init_sources": init_sources}
        )


def test_a_queued_plan_without_init_sources_is_held_to_the_registry():
    from ai_almanac.server.services.forecast_pipeline import (
        UnsupportedInitSource,
        refuse_init_sources_the_registry_rules_out,
    )

    # Queued before models listed their init sources: the plan allows any.
    plan = _plan({"aifs2": (AIFS2, ArchiveLayout.parse({"init_days": "0"}))}, init_source="gfs")
    registry = {"models": [{"id": "aifs2", "init_sources": ["ifs"]}, {"id": "fuxi"}]}

    with pytest.raises(UnsupportedInitSource, match="aifs2 can't start from GFS"):
        refuse_init_sources_the_registry_rules_out(plan, registry)
    refuse_init_sources_the_registry_rules_out(
        _plan({"fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0"}))}), registry
    )


@pytest.mark.parametrize("model_id", ["aifs", "aifsens", "aifs2", "aifs2ens"])
def test_packaged_aifs_models_start_only_from_ifs(model_id):
    from ai_almanac.settings import forecast_model_by_id, get_packaged_forecast_models

    model = ForecastModel.parse(forecast_model_by_id(get_packaged_forecast_models(), model_id))

    assert model.init_sources == ("ifs",)


# --- Issue dates before an init source published a model's fields ------------

AIFS2_WITH_WAVES = ForecastModel.parse(
    {
        "id": "aifs2",
        "earth2studio_class": "AIFS2",
        "init_sources": ["ifs"],
        "first_issue_dates": {"ifs": "2026-05-13"},
    }
)
END_OF_JULY_2026 = dt.date(2026, 7, 31)


def test_a_season_starts_where_the_source_began_publishing_the_models_fields():
    members = {"aifs_v2": (AIFS2_WITH_WAVES, ArchiveLayout.parse({"init_days": "0"}))}

    plan = _plan(members, today=END_OF_JULY_2026, init_source="ifs")

    assert min(plan.run("aifs_v2").issue_dates) >= dt.date(2026, 5, 13)


def test_a_first_issue_date_picked_before_the_source_published_the_models_fields_is_refused():
    members = {"aifs_v2": (AIFS2_WITH_WAVES, ArchiveLayout.parse({"init_days": "0"}))}

    with pytest.raises(
        PlanError,
        match=r"aifs_v2 can't start from IFS \(ECMWF\) data before 13 May 2026.*start on 4 May 2026",
    ):
        _plan(
            members,
            today=END_OF_JULY_2026,
            init_source="ifs",
            first_issue_date=dt.date(2026, 5, 4),
        )


def test_a_season_that_ended_before_the_source_published_the_models_fields_is_refused():
    members = {"aifs_v2": (AIFS2_WITH_WAVES, ArchiveLayout.parse({"init_days": "0"}))}

    with pytest.raises(PlanError, match=r"aifs_v2 can't start .* before 13 May 2026"):
        _plan(members, today=dt.date(2025, 7, 31), init_source="ifs")


def test_the_refusal_names_the_model_and_the_first_date_it_can_start():
    named = ForecastModel.parse(
        {
            "id": "aifs2",
            "display_name": "AIFS2",
            "earth2studio_class": "AIFS2",
            "init_sources": ["ifs"],
            "first_issue_dates": {"ifs": "2026-05-13"},
        }
    )
    members = {"aifs_v2": (named, ArchiveLayout.parse({"init_days": "0"}))}

    with pytest.raises(
        PlanError,
        match=r"^AIFS2 can't start .* Start the issue dates on 13 May 2026 or later, or leave AIFS2",
    ):
        _plan(
            members,
            today=END_OF_JULY_2026,
            init_source="ifs",
            first_issue_date=dt.date(2026, 5, 4),
        )


def test_a_forecast_covers_only_the_issue_dates_it_asks_for():
    members = {"aifs_v2": (AIFS2_WITH_WAVES, ArchiveLayout.parse({"init_days": "0"}))}

    plan = _plan(
        members,
        today=END_OF_JULY_2026,
        init_source="ifs",
        first_issue_date=dt.date(2026, 5, 13),
        last_issue_date=dt.date(2026, 6, 30),
    )

    dates = plan.run("aifs_v2").issue_dates
    assert dates[0] >= dt.date(2026, 5, 13) and dates[-1] <= dt.date(2026, 6, 30)


@pytest.mark.parametrize(
    ("first", "last", "refusal"),
    [
        (dt.date(2026, 4, 1), None, "first issue date, 1 April 2026, is outside the season"),
        (None, dt.date(2026, 8, 15), "last issue date, 15 August 2026, is outside the season"),
        (dt.date(2026, 6, 2), dt.date(2026, 6, 4), "no issue dates fall between"),
    ],
)
def test_issue_dates_outside_the_season_or_holding_none_are_refused(first, last, refusal):
    # Mondays only, so 2-4 June 2026 (Tue-Thu) holds no issue date.
    members = {"fuxi": (FUXI, ArchiveLayout.parse({"init_days": "0"}))}

    with pytest.raises(PlanError, match=refusal):
        _plan(
            members,
            today=END_OF_JULY_2026,
            last_issue_month_day="07-31",
            first_issue_date=first,
            last_issue_date=last,
        )


def test_a_first_issue_date_only_limits_its_own_init_source():
    model = ForecastModel.parse(
        {"id": "fuxi", "earth2studio_class": "FuXi", "first_issue_dates": {"ifs": "2026-05-13"}}
    )
    members = {"fuxi": (model, ArchiveLayout.parse({"init_days": "0"}))}

    assert _plan(members, today=END_OF_JULY_2026, init_source="gfs").run("fuxi")


def test_a_saved_plan_is_held_to_the_registrys_first_issue_dates():
    from ai_almanac.server.services.forecast_pipeline import (
        IssueDatesBeforeInitData,
        refuse_init_sources_the_registry_rules_out,
    )

    # Saved plans carry no first issue dates, so they parse as "any date".
    saved = SeasonPlan(
        2026,
        "ifs",
        45,
        (ModelRun("aifs2", AIFS2, 1.0, GlobalGrid(), (MAY_4, dt.date(2026, 5, 18))),),
    )
    registry = {"models": [{"id": "aifs2", "first_issue_dates": {"ifs": "2026-05-13"}}]}

    with pytest.raises(IssueDatesBeforeInitData, match="before 13 May 2026"):
        refuse_init_sources_the_registry_rules_out(saved, registry)


@pytest.mark.parametrize("model_id", ["aifs2", "aifs2ens"])
def test_packaged_aifs2_models_start_from_ifs_once_it_published_wave_fields(model_id):
    from ai_almanac.settings import forecast_model_by_id, get_packaged_forecast_models

    model = ForecastModel.parse(forecast_model_by_id(get_packaged_forecast_models(), model_id))

    assert model.first_issue_dates == {"ifs": dt.date(2026, 5, 13)}


def test_a_plan_whose_model_has_first_issue_dates_can_key_a_cache():
    plan = _plan(
        {"aifs_v2": (AIFS2_WITH_WAVES, ArchiveLayout.parse({"init_days": "0"}))},
        today=END_OF_JULY_2026,
        init_source="ifs",
        season_start_month_day="05-13",
    )

    assert {plan: "cached"}[plan] == "cached"


@pytest.mark.parametrize("raw", [["ifs", "2026-05-13"], {"ifs": "13 May"}])
def test_unreadable_first_issue_dates_are_refused_as_a_plan_error(raw):
    from ai_almanac.server.services.forecast_pipeline import (
        refuse_init_sources_the_registry_rules_out,
    )

    plan = _plan({"aifs2": (AIFS2, ArchiveLayout.parse({"init_days": "0"}))}, init_source="ifs")

    with pytest.raises(PlanError, match="first_issue_dates must map"):
        refuse_init_sources_the_registry_rules_out(
            plan, {"models": [{"id": "aifs2", "first_issue_dates": raw}]}
        )


def test_first_issue_dates_for_a_source_the_model_cant_use_are_refused():
    with pytest.raises(PlanError, match="doesn't list"):
        ForecastModel.parse(
            {
                "id": "aifs2",
                "earth2studio_class": "AIFS2",
                "init_sources": ["ifs"],
                "first_issue_dates": {"gfs": "2026-05-13"},
            }
        )


@pytest.mark.parametrize("model_id", ["aifs", "aifsens", "aifs2", "aifs2ens"])
def test_aifs_gfs_trajectories_stored_before_the_gfs_fix_are_not_served(
    tmp_path, monkeypatch, model_id
):
    from ai_almanac.server.services import forecast_pipeline

    key = TrajectoryKey(model_id, "gfs")
    monkeypatch.setattr(forecast_pipeline, "TRAJECTORY_CACHE_VERSION_BUMPS", {})
    forecast_pipeline.write_stored_trajectory(tmp_path, key, MAY_4, _trajectory())
    monkeypatch.undo()

    assert forecast_pipeline.stored_issue_dates(tmp_path, key) == set()


def test_bumping_aifs2_from_gfs_keeps_its_ifs_trajectories(tmp_path):
    from ai_almanac.server.services import forecast_pipeline

    key = TrajectoryKey("aifs2", "ifs")
    forecast_pipeline.write_stored_trajectory(tmp_path, key, MAY_4, _trajectory())

    assert forecast_pipeline.stored_issue_dates(tmp_path, key) == {MAY_4}


# --- Rain plausibility --------------------------------------------------------


def test_real_looking_rain_from_successive_issue_dates_passes():
    from ai_almanac.server.services.forecast_pipeline import (
        check_rain_follows_issue_date,
        check_rain_is_plausible,
        day_one_rain,
    )

    earlier, later = day_one_rain(_rainy_trajectory(MAY_4)), day_one_rain(_rainy_trajectory(MAY_7))
    check_rain_is_plausible(later)
    assert check_rain_follows_issue_date((MAY_4, earlier), MAY_7, later)[0] == MAY_7


def test_rain_with_no_values_on_day_one_is_refused():
    import numpy as np

    from ai_almanac.server.services.forecast_pipeline import (
        ImplausibleRainfall,
        check_rain_is_plausible,
    )

    with pytest.raises(ImplausibleRainfall, match="missing or nearly uniform"):
        check_rain_is_plausible(np.full(10, np.nan))


def test_rain_that_is_nearly_uniform_worldwide_is_refused():
    from ai_almanac.server.services.forecast_pipeline import (
        ImplausibleRainfall,
        check_rain_is_plausible,
        day_one_rain,
    )

    with pytest.raises(ImplausibleRainfall, match="nearly uniform"):
        check_rain_is_plausible(day_one_rain(_drizzle_trajectory(MAY_4)))


def test_rain_that_barely_changes_between_issue_dates_is_refused():
    import numpy as np

    from ai_almanac.server.services.forecast_pipeline import (
        ImplausibleRainfall,
        check_rain_follows_issue_date,
        day_one_rain,
    )

    earlier = day_one_rain(_rainy_trajectory(MAY_4))
    later = earlier * 1.05 + np.random.default_rng(0).normal(0, 1e-5, earlier.shape)

    with pytest.raises(ImplausibleRainfall, match="2026-05-07 barely differs from 2026-05-04"):
        check_rain_follows_issue_date((MAY_4, earlier), MAY_7, later)


def test_issue_dates_too_close_together_are_not_compared():
    from ai_almanac.server.services.forecast_pipeline import (
        check_rain_follows_issue_date,
        day_one_rain,
    )

    day_one = day_one_rain(_rainy_trajectory(MAY_4))
    next_day = MAY_4 + dt.timedelta(days=1)

    # A day apart, real weather overlaps; the reference stays for later dates.
    assert check_rain_follows_issue_date((MAY_4, day_one), next_day, day_one)[0] == MAY_4


def test_assembly_refuses_a_season_whose_rain_ignores_the_issue_date(tmp_path):
    from ai_almanac.server.services.forecast_pipeline import (
        ImplausibleRainfall,
        assemble_season_netcdf,
        write_stored_trajectory,
    )

    # Each date stored by its own chunk (as ensembles are), so no rollout compared them.
    for issue_date in FUXI_RUN.issue_dates:
        write_stored_trajectory(tmp_path / "store", FUXI_GFS, issue_date, _rainy_trajectory(MAY_4))

    with pytest.raises(ImplausibleRainfall, match="barely differs"):
        assemble_season_netcdf(
            tmp_path / "store", FUXI_GFS, FUXI_RUN, tmp_path / "scratch", tmp_path / "2026.nc"
        )


def test_a_rollout_failing_without_a_message_names_the_error(tmp_path, monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    class FSTimeoutError(Exception):
        pass

    def time_out(*_args):
        raise FSTimeoutError()

    _fake_rollout_env(monkeypatch, _RecordingSource())
    monkeypatch.setattr(forecast_pipeline, "_daily_precip_trajectory", time_out)

    with pytest.raises(RuntimeError, match="Issue date 2026-05-04 failed: FSTimeoutError$"):
        forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [MAY_4], tmp_path, tmp_path)


def test_ifs_starts_from_googles_mirror_with_a_budget_for_throttled_downloads(monkeypatch):
    import sys
    from types import ModuleType

    from ai_almanac.server.services.forecast_pipeline import resolve_data_source

    built = {}
    data = ModuleType("earth2studio.data")
    data.IFS = lambda **options: built.update(options)
    package = ModuleType("earth2studio")
    package.data = data
    monkeypatch.setitem(sys.modules, "earth2studio", package)
    monkeypatch.setitem(sys.modules, "earth2studio.data", data)

    resolve_data_source("ifs")

    assert built["source"] == "google"
    assert built["async_timeout"] > 600


def test_roll_out_stores_no_trajectory_with_implausible_rain(tmp_path, monkeypatch):
    from ai_almanac.server.services import forecast_pipeline

    _fake_rollout_env(monkeypatch, _RecordingSource())
    monkeypatch.setattr(
        forecast_pipeline,
        "_daily_precip_trajectory",
        lambda model, data, issue_date, *_args: _drizzle_trajectory(issue_date),
    )

    with pytest.raises(
        RuntimeError, match="Issue date 2026-05-04 failed: Day-1 rain is missing or nearly"
    ):
        forecast_pipeline.roll_out_issue_dates(FUXI_RUN, FUXI_GFS, [MAY_4], tmp_path, tmp_path)
    assert forecast_pipeline.stored_issue_dates(tmp_path, FUXI_GFS) == set()


def test_the_local_runner_holds_a_queued_plan_to_the_packaged_registry():
    from ai_almanac.envs import forecast_entrypoint
    from ai_almanac.server.services.forecast_pipeline import UnsupportedInitSource

    # AIFS2 here lists no init sources, as a plan queued before they existed.
    plan = _plan({"aifs2": (AIFS2, ArchiveLayout.parse({"init_days": "0"}))}, init_source="gfs")

    with pytest.raises(UnsupportedInitSource, match="AIFS2 can't start from GFS"):
        forecast_entrypoint._season_plan({"season_plan": plan.to_dict()})


def test_rainfall_is_found_under_the_12_hour_statistic_label_earth2studio_1_uses() -> None:
    import numpy as np
    import xarray as xr

    from ai_almanac.server.services.forecast_pipeline import select_variable

    dataset = xr.Dataset(
        {
            "t2m": ("lead_time", np.zeros(2)),
            "tp:sum:12h": ("lead_time", np.array([0.0, 0.004])),
        }
    )

    rain = select_variable(dataset, "tp")

    assert rain.name == "tp:sum:12h"


def test_a_season_ending_before_it_starts_issues_into_the_next_year():
    dates = season_issue_dates(
        "12-01",
        [],
        2026,
        ["12-01", "01-15", "02-20", "06-01"],
        today=dt.date(2027, 3, 1),
        last_issue_month_day="02-28",
    )

    assert dates == [dt.date(2026, 12, 1), dt.date(2027, 1, 15), dt.date(2027, 2, 20)]


def test_a_last_issue_date_missing_from_the_year_it_falls_in_is_a_plan_error():
    from ai_almanac.server.services.forecast_pipeline import PlanError

    with pytest.raises(PlanError, match="not a date in 2029"):
        season_issue_dates(
            "12-01", [0], 2028, today=dt.date(2029, 3, 1), last_issue_month_day="02-29"
        )
