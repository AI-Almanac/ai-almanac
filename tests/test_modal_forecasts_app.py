"""The forecast Modal app loads forecast_pipeline.py by file path, the way its
containers do. These run that loader locally so a module that only breaks when
loaded that way fails here instead of on Modal."""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.helpers.files import mark_trajectory_stored

_APP_PATH = Path(__file__).parents[1] / "modal" / "forecasts_app.py"


@pytest.fixture(scope="module")
def forecasts_app():
    sys.modules.pop("forecast_pipeline", None)
    spec = importlib.util.spec_from_file_location("almanac_forecasts_app", _APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("forecast_pipeline", None)


def test_the_bundled_pipeline_builds_store_keys_when_loaded_by_path(forecasts_app):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    key = pipeline.TrajectoryKey("fuxi", "gfs", lead_day=2)

    assert key.uri("gs://bucket/season-forecasts", dt.date(2026, 5, 4)) == (
        "gs://bucket/season-forecasts/fuxi/gfs/v2/lead2d/2026-05-04.nc"
    )


def test_the_bundled_pipeline_plans_a_season_when_loaded_by_path(forecasts_app):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    plan = pipeline.plan_season(
        {
            "fuxi": (
                pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"}),
                pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
            )
        },
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=dt.date(2020, 5, 12),
    )

    assert pipeline.SeasonPlan.parse(plan.to_dict()) == plan


def test_a_smoke_plan_error_reaches_the_local_client_as_a_builtin(forecasts_app, monkeypatch):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    monkeypatch.setattr(forecasts_app, "_load_pipeline", lambda: pipeline)
    monkeypatch.setattr(forecasts_app, "_load_model_registry", lambda: {"models": []})

    with pytest.raises(ValueError, match="Unknown forecast model id") as raised:
        forecasts_app.plan_smoke_season.local("nope", {}, "05-01", "gfs", 2, 2)

    assert type(raised.value) is ValueError


def test_every_season_function_the_runner_calls_is_registered(forecasts_app):
    functions = set(forecasts_app.app.registered_functions)

    assert {"run_forecast", "roll_out_missing_dates", "publish_season"} <= functions
    assert {f"run_season_rollouts_{env}" for env in forecasts_app.INFERENCE_IMAGES} <= functions
    assert {
        f"run_season_rollouts_{env}_40gb" for env in forecasts_app.INFERENCE_IMAGES
    } <= functions


def test_catalog_routes_by_model_even_when_the_environment_is_shared(forecasts_app):
    pipeline = forecasts_app._pipeline_here()
    for entry in forecasts_app._load_model_registry()["models"]:
        model_id = entry["id"]
        model = pipeline.ForecastModel.parse(entry)
        run = SimpleNamespace(model=model, member="regional_alias")
        expected = "A100-80GB" if model_id == "aifsens" else "A100-40GB"
        assert forecasts_app._rollout_gpu(run) == expected
        assert (
            forecasts_app._rollout_function(run, expected)
            is forecasts_app.SEASON_ROLLOUT_FNS[model.env, expected]
        )
    assert forecasts_app._warming_gpu("base") == "A100-80GB"
    assert forecasts_app._warming_gpu("aifs2") == "A100-40GB"


MAY_4, MAY_7, MAY_11 = dt.date(2020, 5, 4), dt.date(2020, 5, 7), dt.date(2020, 5, 11)


class _FakeCall:
    def __init__(self, result):
        self._result = result
        self.cancelled = False

    def get(self):
        return self._result()

    def cancel(self):
        self.cancelled = True


class _FakeRollouts:
    """Stands in for run_season_rollouts_<env>: each spawn is one GPU
    container's chunk, which stores its dates (or fails) as the real one does."""

    def __init__(self, pipeline, store: Path, failing_member: str | None = None):
        self.pipeline, self.store, self.failing_member = pipeline, store, failing_member
        self.calls: list[tuple[str, list[str]]] = []

    def spawn(self, member, config, issue_dates):
        self.calls.append((member, issue_dates))
        return _FakeCall(lambda: self._roll_out(member, config, issue_dates))

    def _roll_out(self, member, config, issue_dates):
        if member == self.failing_member:
            raise RuntimeError(f"GPU fell over rolling out {member}")
        plan = self.pipeline.SeasonPlan.parse(config["season_plan"])
        key = plan.key(plan.run(member))
        for issue_date in issue_dates:
            mark_trajectory_stored(self.store, key, dt.date.fromisoformat(issue_date))


def _trajectory():
    import numpy as np
    import xarray as xr

    return xr.DataArray(
        np.zeros((2, 2, 2), dtype="float32"),
        dims=("day", "lat", "lon"),
        coords={"day": [0, 1], "lat": [1.0, 2.0], "lon": [10.0, 11.0]},
        name="tp",
    )


class _FakeVolume:
    def __init__(self):
        self.reloads = 0
        self.commits = 0

    def reload(self):
        self.reloads += 1

    def commit(self):
        self.commits += 1


@pytest.fixture
def season(forecasts_app, monkeypatch, tmp_path):
    """The season phases against a Volume-style store in tmp_path, with the
    GPU functions stubbed and assembly recorded instead of run."""
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    assembled: list[tuple] = []

    def fake_assemble(store, key, run, scratch_root, out_path):
        assembled.append((run.member, run.issue_dates))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"season")
        return out_path

    monkeypatch.setattr(forecasts_app, "_VOLUME_STORE", tmp_path)
    monkeypatch.setattr(forecasts_app, "forecast_volume", _FakeVolume())
    monkeypatch.setattr(pipeline, "assemble_season_netcdf", fake_assemble)

    def config(models: dict[str, tuple[str, str]]) -> dict:
        """{member: (registry id, env)} -> a job config with a frozen plan."""
        plan = pipeline.plan_season(
            {
                member: (
                    pipeline.ForecastModel.parse(
                        {"id": model_id, "earth2studio_class": "FuXi", "env": env}
                    ),
                    pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
                )
                for member, (model_id, env) in models.items()
            },
            season=2020,
            season_start_month_day="05-01",
            init_source="gfs",
            today=MAY_11,
        )
        return {"season_plan": plan.to_dict()}

    def gpus(failing_member: str | None = None) -> _FakeRollouts:
        rollouts = _FakeRollouts(pipeline, tmp_path, failing_member)
        monkeypatch.setattr(forecasts_app, "SEASON_ROLLOUT_FNS", {("base", "A100-40GB"): rollouts})
        return rollouts

    def store(model_id: str, *issue_dates):
        key = pipeline.TrajectoryKey(model_id, "gfs")
        for issue_date in issue_dates:
            mark_trajectory_stored(tmp_path, key, issue_date)

    return SimpleNamespace(
        app=forecasts_app,
        config=config,
        gpus=gpus,
        store=store,
        store_root=tmp_path,
        assembled=assembled,
    )


FUXI_ONLY = {"fuxi": ("fuxi", "base")}


def test_a_fully_stored_season_starts_no_gpu_container(season):
    gpus = season.gpus()
    season.store("fuxi", MAY_4, MAY_7, MAY_11)

    failures = season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))

    assert failures == {}
    assert gpus.calls == []


def test_missing_dates_fan_out_across_gpu_containers(season, monkeypatch):
    monkeypatch.setattr(season.app, "DATES_PER_ROLLOUT", 1)
    gpus = season.gpus()
    season.store("fuxi", MAY_7)

    season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))

    # One container per missing date, all spawned before any is awaited.
    assert gpus.calls == [("fuxi", ["2020-05-04"]), ("fuxi", ["2020-05-11"])]


@pytest.mark.parametrize("second_fails", [False, True])
@pytest.mark.parametrize(
    "message",
    [
        "CUDA out of memory. Tried to allocate 2 GiB",
        "RESOURCE_EXHAUSTED: Out of memory while trying to allocate 1024 bytes",
        "CUDA failure 2: out of memory",
        "onnxruntime::BFCArena::AllocateRawInternal Failed to allocate memory",
    ],
)
def test_only_one_larger_gpu_retry_on_cuda_exhaustion(season, second_fails, message):
    small = season.gpus()
    large = _FakeRollouts(small.pipeline, small.store)
    season.app.SEASON_ROLLOUT_FNS["base", "A100-80GB"] = large

    def oom(*_args):
        raise RuntimeError(f"Issue date failed: {message}")

    small._roll_out = oom
    if second_fails:
        large._roll_out = oom
    failures = season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))
    assert len(small.calls) == 1
    assert large.calls == small.calls
    assert bool(failures) == second_fails


@pytest.mark.parametrize("message", ["RESOURCE_EXHAUSTED: quota", "input file unavailable"])
def test_non_memory_errors_do_not_retry_on_a_larger_gpu(forecasts_app, message):
    assert not forecasts_app._cuda_out_of_memory(RuntimeError(message))


def test_larger_gpu_reads_the_store_before_resuming_a_partial_chunk(season, monkeypatch):
    pipeline = season.app._pipeline_here()
    attempts = []

    def roll_out(_run, key, missing, _scratch, store):
        attempts.append(missing)
        if len(attempts) == 1:
            pipeline.write_stored_trajectory(store, key, missing[0], _trajectory())
            raise RuntimeError("CUDA_ERROR_OUT_OF_MEMORY")
        for issue in missing:
            pipeline.write_stored_trajectory(store, key, issue, _trajectory())

    def spawn(*args):
        return _FakeCall(lambda: season.app._season_rollouts_impl(*args))

    monkeypatch.setattr(pipeline, "roll_out_issue_dates", roll_out)
    monkeypatch.setattr(
        season.app,
        "SEASON_ROLLOUT_FNS",
        {("base", gpu): SimpleNamespace(spawn=spawn) for gpu in ("A100-40GB", "A100-80GB")},
    )
    assert season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY)) == {}
    assert attempts == [[MAY_4, MAY_7, MAY_11], [MAY_7, MAY_11]]


def test_members_sharing_a_model_roll_out_its_dates_once(season):
    gpus = season.gpus()
    shared = {"fuxi_india": ("fuxi", "base"), "fuxi_india_wide": ("fuxi", "base")}

    season.app.roll_out_missing_dates.local(season.config(shared))

    rolled_out = [date for _, dates in gpus.calls for date in dates]
    assert sorted(rolled_out) == ["2020-05-04", "2020-05-07", "2020-05-11"]


def test_a_failed_chunk_fails_every_member_sharing_its_model(season):
    season.gpus(failing_member="fuxi_india")
    models = {
        "fuxi_india": ("fuxi", "base"),
        "fuxi_india_wide": ("fuxi", "base"),
        "graphcast": ("graphcast", "base"),
    }

    failures = season.app.roll_out_missing_dates.local(season.config(models))

    assert set(failures) == {"fuxi_india", "fuxi_india_wide"}
    assert "GPU fell over" in failures["fuxi_india_wide"]
    assert "2020-05-04" in failures["fuxi_india_wide"]  # names the failed chunk's dates


def test_a_chunk_failing_without_a_message_names_the_error(season):
    rollouts = season.gpus()

    def time_out(*_args):
        raise TimeoutError()

    rollouts._roll_out = time_out

    failures = season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))

    assert failures["fuxi"].startswith("TimeoutError (2020-05-04")


def test_a_model_with_no_rollout_image_is_refused_by_name(season):
    season.gpus()

    with pytest.raises(ValueError, match="fuxi runs in environment 'gpu9'"):
        season.app.roll_out_missing_dates.local(season.config({"fuxi": ("fuxi", "gpu9")}))


class _FakeBucket:
    """Records each object a container publishes, in the order it is written;
    an upload whose name ``fails`` accepts raises instead."""

    def __init__(self):
        self.written: list[str] = []
        self.fails = lambda name: False

    def bucket(self, name):
        return self

    def blob(self, name):
        bucket = self

        class _Blob:
            def upload_from_filename(self, filename, content_type=None):
                self.upload_from_string(b"")

            def upload_from_string(self, data, content_type=None):
                if bucket.fails(name):
                    raise ConnectionError(f"upload of {name} failed")
                bucket.written.append(name)

        return _Blob()


@pytest.fixture
def output_bucket(season, monkeypatch):
    from google.cloud import storage

    bucket = _FakeBucket()
    monkeypatch.setattr(storage, "Client", lambda: bucket)
    monkeypatch.setattr(season.app, "_write_gcp_credentials_from_secret", lambda: None)
    return bucket


@pytest.fixture
def published(season, monkeypatch, output_bucket):
    """Exercise real assembly and the map writer when checking the published map."""
    from ai_almanac.server.services.forecast_pipeline import assemble_season_netcdf

    monkeypatch.setattr(
        season.app._load_pipeline(), "assemble_season_netcdf", assemble_season_netcdf
    )
    pipeline = season.app._load_pipeline()
    key = pipeline.TrajectoryKey("fuxi", "gfs")
    for seed, issue_date in enumerate((MAY_4, MAY_7, MAY_11)):
        rain = _trajectory().copy(data=np.random.default_rng(seed).gamma(0.5, 8.0, (2, 2, 2)))
        pipeline.write_stored_trajectory(season.store_root, key, issue_date, rain.astype("float32"))
    return output_bucket


def test_a_raw_season_is_published_with_its_map_and_hands_nothing_on(season, published):
    handed_on = season.app.publish_season.local(
        "job-1", "fuxi", season.config(FUXI_ONLY), "outputs"
    )

    assert handed_on is None
    assert "job-1/output/fuxi_season_forecast.nc" in published.written
    maps = [name for name in published.written if name.startswith("job-1/derived/maps/v1/raw/")]
    assert maps[-1] == "job-1/derived/maps/v1/raw/fuxi/zarr.json"  # root last: complete


def test_a_season_whose_map_fails_to_upload_is_still_published_without_a_root(season, published):
    published.fails = lambda name: name.endswith("/tp/zarr.json")

    season.app.publish_season.local("job-1", "fuxi", season.config(FUXI_ONLY), "outputs")

    assert "job-1/output/fuxi_season_forecast.nc" in published.written
    assert "job-1/derived/maps/v1/raw/fuxi/zarr.json" not in published.written


@pytest.fixture
def file_uploads(season, monkeypatch, output_bucket):
    season.store("fuxi", MAY_4, MAY_7, MAY_11)
    monkeypatch.setattr(season.app, "_publish_season_map", lambda *_: None)
    return output_bucket


def test_a_raw_season_that_fails_to_upload_fails(season, file_uploads):
    file_uploads.fails = lambda name: name.startswith("job-1/output/")

    with pytest.raises(ConnectionError):
        season.app.publish_season.local("job-1", "fuxi", season.config(FUXI_ONLY), "outputs")


_SCORED = {"blend_config_snapshot": {"model_names": ["fuxi"]}}


@pytest.mark.parametrize("upload_fails", [False, True], ids=["published", "upload-failed"])
def test_a_scored_season_hands_its_bundle_to_the_blend(season, file_uploads, upload_fails):
    file_uploads.fails = lambda name: upload_fails

    bundle = season.app.publish_season.local(
        "job-1", "fuxi", season.config(FUXI_ONLY) | _SCORED, "outputs"
    )

    assert file_uploads.written == (
        [] if upload_fails else ["job-1/output/fuxi_season_forecast.nc"]
    )
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        assert archive.getnames() == ["2020.nc"]
        assert archive.extractfile("2020.nc").read() == b"season"


def test_assembly_refuses_a_season_the_store_is_missing_dates_for(season):
    season.store("fuxi", MAY_4)

    with pytest.raises(RuntimeError, match="no stored trajectory for"):
        season.app.publish_season.local("job-1", "fuxi", season.config(FUXI_ONLY), "outputs")
    assert season.assembled == []


def test_a_failed_rollout_still_commits_what_it_wrote_to_the_volume(
    forecasts_app, monkeypatch, tmp_path
):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    volume = _FakeVolume()

    def fail_midway(*_args):
        raise RuntimeError("GPU fell over on the second date")

    monkeypatch.setattr(forecasts_app, "_VOLUME_STORE", tmp_path)
    monkeypatch.setattr(forecasts_app, "forecast_volume", volume)
    monkeypatch.setattr(pipeline, "roll_out_issue_dates", fail_midway)
    plan = pipeline.plan_season(
        {
            "fuxi": (
                pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"}),
                pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
            )
        },
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=MAY_11,
    )

    with pytest.raises(RuntimeError, match="fell over"):
        forecasts_app._season_rollouts_impl(
            "fuxi", {"season_plan": plan.to_dict()}, ["2020-05-04", "2020-05-07"]
        )

    assert volume.commits == 1


def test_a_failed_volume_commit_does_not_hide_the_rollout_error(
    forecasts_app, monkeypatch, tmp_path
):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)

    class _BrokenVolume:
        def reload(self):
            pass

        def commit(self):
            raise OSError("volume unavailable")

    def fail_midway(*_args):
        raise RuntimeError("GPU fell over on the second date")

    monkeypatch.setattr(forecasts_app, "_VOLUME_STORE", tmp_path)
    monkeypatch.setattr(forecasts_app, "forecast_volume", _BrokenVolume())
    monkeypatch.setattr(pipeline, "roll_out_issue_dates", fail_midway)
    plan = pipeline.plan_season(
        {
            "fuxi": (
                pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"}),
                pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
            )
        },
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=MAY_11,
    )

    with pytest.raises(RuntimeError, match="fell over"):
        forecasts_app._season_rollouts_impl(
            "fuxi", {"season_plan": plan.to_dict()}, ["2020-05-04", "2020-05-07"]
        )


def test_run_forecast_fails_a_job_queued_without_a_season_plan(forecasts_app, monkeypatch):
    """A job submitted before season plans existed fails with a clear reason
    instead of starting any season work."""
    forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    started: list = []
    monkeypatch.setattr(
        forecasts_app.roll_out_missing_dates, "remote", lambda *a: started.append(a)
    )
    monkeypatch.delenv("SERVICE_ACCOUNT_JSON", raising=False)

    with pytest.raises(RuntimeError, match="season_plan") as exc:
        forecasts_app.run_forecast.local(
            "job-old", {"blend_config_snapshot": {"model_names": ["fuxi"]}}, ""
        )

    assert "no season plan" in str(exc.value)
    assert started == []


def test_a_raw_forecast_that_cannot_reach_storage_spends_no_gpu_time(forecasts_app, monkeypatch):
    """Without a blend the raw seasons are all a forecast delivers, so when they cannot
    be published the run says so before any inference starts."""
    forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    started: list = []
    monkeypatch.setattr(
        forecasts_app.roll_out_missing_dates, "remote", lambda *a: started.append(a)
    )

    def no_credentials():
        raise RuntimeError("no service account")

    monkeypatch.setattr(forecasts_app, "_write_gcp_credentials_from_secret", no_credentials)

    with pytest.raises(RuntimeError, match="Cloud Storage could not be reached"):
        forecasts_app.run_forecast.local("job-raw", {"blend_config_snapshot": None}, "out")

    assert started == []


def test_the_gpu_skips_dates_another_job_stored_after_the_sweep(
    forecasts_app, monkeypatch, tmp_path
):
    pipeline = forecasts_app._load_pipeline(forecasts_app.FORECAST_PIPELINE_PY)
    rolled_out: list = []
    monkeypatch.setattr(forecasts_app, "_VOLUME_STORE", tmp_path)
    monkeypatch.setattr(forecasts_app, "forecast_volume", _FakeVolume())
    monkeypatch.setattr(
        pipeline, "roll_out_issue_dates", lambda run, key, dates, *_: rolled_out.append(dates)
    )
    plan = pipeline.plan_season(
        {
            "fuxi": (
                pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"}),
                pipeline.ArchiveLayout.parse({"init_days": "0,3"}),
            )
        },
        season=2020,
        season_start_month_day="05-01",
        init_source="gfs",
        today=MAY_11,
    )
    mark_trajectory_stored(tmp_path, pipeline.TrajectoryKey("fuxi", "gfs"), MAY_4)

    forecasts_app._season_rollouts_impl(
        "fuxi", {"season_plan": plan.to_dict()}, ["2020-05-04", "2020-05-07"]
    )

    assert rolled_out == [[MAY_7]]


def test_more_chunks_than_the_phase_has_rounds_for_are_flagged(season, monkeypatch, capsys):
    monkeypatch.setattr(season.app, "DATES_PER_ROLLOUT", 1)
    monkeypatch.setattr(season.app, "MAX_PARALLEL_ROLLOUTS", 1)
    monkeypatch.setattr(season.app, "ROLLOUT_ROUNDS_PER_PHASE", 1)
    season.gpus()

    season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))

    assert "exceed 1 rounds of 1 containers" in capsys.readouterr().out


def test_gpu_calls_still_running_are_cancelled_when_the_phase_dies(season, monkeypatch):
    monkeypatch.setattr(season.app, "DATES_PER_ROLLOUT", 1)
    spawned: list[_FakeCall] = []

    class _GpusThatStopSpawning:
        def spawn(self, member, config, issue_dates):
            if spawned:
                raise RuntimeError("Modal refused the second container")
            spawned.append(_FakeCall(lambda: None))
            return spawned[-1]

    monkeypatch.setattr(
        season.app, "SEASON_ROLLOUT_FNS", {("base", "A100-40GB"): _GpusThatStopSpawning()}
    )

    with pytest.raises(RuntimeError, match="refused"):
        season.app.roll_out_missing_dates.local(season.config(FUXI_ONLY))

    assert [call.cancelled for call in spawned] == [True]


def test_a_failed_rollout_skips_assembling_the_other_members(season, monkeypatch):
    plan = season.app._season_plan(
        season.app._load_pipeline(),
        season.config({"fuxi": ("fuxi", "base"), "graphcast": ("graphcast", "base")}),
    )
    assembled: list = []
    monkeypatch.setattr(
        season.app.roll_out_missing_dates, "remote", lambda config: {"fuxi": "GPU fell over"}
    )
    monkeypatch.setattr(season.app.publish_season, "spawn", lambda *args: assembled.append(args))
    failures: dict[str, str] = {}

    published = season.app._publish_seasons("job-1", plan, {}, "out", failures)

    assert published == {}
    assert assembled == []
    assert failures == {"fuxi (season)": "GPU fell over"}


def test_the_run_log_says_why_each_member_failed(season, monkeypatch):
    """The GPU containers' own output stays in Modal, so the run log users see
    has to carry each failure's reason itself."""
    from google.cloud import storage

    uploaded: dict[str, str] = {}
    monkeypatch.setattr(season.app, "_write_gcp_credentials_from_secret", lambda: None)
    monkeypatch.setattr(storage, "Client", object)
    monkeypatch.setattr(
        season.app,
        "_upload_run_log_to_gcs",
        lambda client, bucket, job_id, log: uploaded.update(log=log),
    )
    monkeypatch.setattr(
        season.app.roll_out_missing_dates,
        "remote",
        lambda config: {"fuxi": "Issue date 2020-05-04 failed: FSTimeoutError"},
    )

    with pytest.raises(RuntimeError, match="fuxi"):
        season.app.run_forecast.local(
            "job-1", season.config(FUXI_ONLY) | {"blend_config_snapshot": None}, "out"
        )

    assert "fuxi (season) failed: Issue date 2020-05-04 failed: FSTimeoutError" in uploaded["log"]
