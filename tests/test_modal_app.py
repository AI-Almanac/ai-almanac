"""Modal app smoke test — guards the runner <-> app contract.

The Modal app (`modal/app.py`) is deployed separately and runs on Modal, so it
can't be exercised locally. This only verifies it loads and that the app/function
names the ModalRunner spawns actually exist, so a rename on either side fails
here instead of at deploy time.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from ai_almanac.settings import settings

_APP_PATH = Path(__file__).parents[1] / "modal" / "app.py"


def _load_modal_app():
    spec = importlib.util.spec_from_file_location("almanac_modal_app", _APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def almanac_modules(monkeypatch):
    """The server modules benchmark_image copies under /almanac, importable by their image names."""
    import sys

    from ai_almanac.server.services import focus_area, romp

    monkeypatch.setitem(sys.modules, "focus_area", focus_area)
    monkeypatch.setitem(sys.modules, "almanac_romp", romp)


def test_modal_app_matches_runner_configuration() -> None:
    module = _load_modal_app()
    assert module.app.name == settings.modal_app_name
    # The function the ModalRunner spawns must be defined on the app.
    assert hasattr(module, settings.modal_function_name)


def test_romp_env_json_encodes_onset_rule_params(almanac_modules) -> None:
    import json

    module = _load_modal_app()
    config = {
        "model_name": "fuxi",
        "romp_params": {"onset_rule": "two_stage", "onset_rule_params": {"stage1_mm": 15.0}},
    }
    env = module._romp_env(config, Path("o"), Path("m"), Path("out"), Path("fig"))

    assert env["ROMP_ONSET_RULE"] == "two_stage"
    assert json.loads(env["ROMP_ONSET_RULE_PARAMS"]) == {"stage1_mm": 15.0}


def test_area_of_interest_reaches_romp_as_a_mask_on_the_staged_obs_grid(
    tmp_path: Path, almanac_modules
) -> None:
    import numpy as np
    import xarray as xr

    module = _load_modal_app()
    local_obs, local_model, local_out, local_fig = module._stage_paths(tmp_path)
    lat, lon = np.arange(3.0, 15.01, 0.25), np.arange(33.0, 48.01, 0.25)
    xr.DataArray(
        np.zeros((lat.size, lon.size), dtype="f4"),
        dims=("lat", "lon"),
        coords={"lat": lat, "lon": lon},
        name="RAINFALL",
    ).to_netcdf(local_obs / "obs_2020.nc")
    box = {"lat_min": 8.0, "lat_max": 12.0, "lon_min": 38.0, "lon_max": 40.0}
    config = {"model_name": "m", "romp_params": {"focus_area": box}}

    masked = module._with_focus_mask(config, local_obs, tmp_path)
    env = module._romp_env(masked, local_obs, local_model, local_out, local_fig)

    mask = xr.open_dataset(env["ROMP_NC_MASK"])["mask"]
    assert int(mask.sum()) == 17 * 9
    assert "ROMP_FOCUS_AREA" not in env


def test_model_file_units_and_dims_reach_romp(tmp_path: Path, almanac_modules) -> None:
    import json

    module = _load_modal_app()
    dims = {"init_time": "time", "step": "prediction_timedelta_daily", "member": "number"}
    config = {"model_name": "m", "model_config": {"unit_cvt": 1000.0, "forecast_dims": dims}}

    env = module._romp_env(config, *module._stage_paths(tmp_path))

    assert float(env["ROMP_UNIT_CVT"]) == 1000.0
    assert json.loads(env["ROMP_MODEL_DIMS"]) == dims


def test_dim_names_that_are_not_plain_names_never_reach_romp(
    tmp_path: Path, almanac_modules
) -> None:
    from pydantic import ValidationError

    module = _load_modal_app()
    config = {"model_name": "m", "model_config": {"forecast_dims": {"init_time": "a'); x('"}}}

    with pytest.raises(ValidationError):
        module._romp_env(config, *module._stage_paths(tmp_path))


class _FakeGcsClient:
    def __init__(self, names: list[str]) -> None:
        self._names = names

    def list_blobs(self, bucket_name: str, prefix: str, delimiter: str):
        from types import SimpleNamespace

        return [SimpleNamespace(name=prefix + name) for name in self._names]

    def bucket(self, bucket_name: str):
        return bucket_name


def test_a_model_year_that_fails_to_download_stops_the_run_before_romp(
    tmp_path: Path, monkeypatch
) -> None:
    from google.cloud.storage import transfer_manager

    def download_many_to_path(bucket, names, destination_directory, **kwargs):
        return [ConnectionError("Broken pipe") if name == "2006.nc" else None for name in names]

    monkeypatch.setattr(transfer_manager, "download_many_to_path", download_many_to_path)
    module = _load_modal_app()
    client = _FakeGcsClient(["2005.nc", "2006.nc", "2007.nc"])

    with pytest.raises(RuntimeError, match=r"1 model file\(s\): 2006\.nc: Broken pipe"):
        module._stage_gcs_prefix(client, "gs://bucket/models/", tmp_path, "model")


@pytest.fixture
def requested_downloads(monkeypatch) -> list[str]:
    """The object names each staging call asks the GCS transfer manager for."""
    from google.cloud.storage import transfer_manager

    requested: list[str] = []

    def download_many_to_path(bucket, names, destination_directory, **kwargs):
        requested.extend(names)
        return [None for _ in names]

    monkeypatch.setattr(transfer_manager, "download_many_to_path", download_many_to_path)
    return requested


def test_only_the_files_a_run_keeps_are_staged(
    tmp_path: Path, requested_downloads: list[str]
) -> None:
    module = _load_modal_app()
    client = _FakeGcsClient(["1999.nc", "2005.nc", "2006.nc", "notes.txt"])
    keep = {"2005.nc", "2006.nc", "2007.nc"}.__contains__

    staged = module._stage_gcs_prefix(client, "gs://bucket/models/", tmp_path, "model", keep)

    assert (staged, requested_downloads) == (2, ["2005.nc", "2006.nc"])


def test_model_files_are_staged_by_the_pattern_romp_opens_them_by(
    tmp_path: Path, requested_downloads: list[str], almanac_modules
) -> None:
    module = _load_modal_app()
    client = _FakeGcsClient(["2005.nc", "my_model_2005.nc", "my_model_1999.nc"])
    config = {
        "obs_dir": "gs://bucket/obs",
        "model_dir": "gs://bucket/models",
        "romp_params": {"start_date": "2005-05-01", "end_date": "2007-07-31"},
        "model_config": {"file_pattern": "my_model_{}.nc"},
    }

    module._stage_benchmark_inputs(client, config, tmp_path / "obs", tmp_path / "model")

    # The fake lists the same three objects in both folders; obs staging takes them all.
    obs_files, model_files = requested_downloads[:3], requested_downloads[3:]
    assert (len(obs_files), model_files) == (3, ["my_model_2005.nc"])


def test_a_failing_benchmark_step_leaves_its_error_in_the_run_log() -> None:
    import io
    import sys
    from contextlib import redirect_stdout

    module = _load_modal_app()
    run_log = io.StringIO()
    failing_step = [sys.executable, "-c", "import sys; sys.exit('Not enough forecast time steps')"]

    with redirect_stdout(module._LogTee(run_log)):
        exit_code = module._run_subprocess(failing_step, env=dict(os.environ))

    assert exit_code == 1
    assert "Not enough forecast time steps" in run_log.getvalue()


class _FakeS3:
    def __init__(self, keys: list[str], broken: frozenset[str] = frozenset()) -> None:
        self.keys = keys
        self.broken = broken

    def find(self, prefix: str, maxdepth: int):
        return [key for key in self.keys if key.rpartition("/")[0] == prefix]

    def get_file(self, key: str, destination: str) -> None:
        if key.rpartition("/")[2] in self.broken:
            raise ConnectionError("Broken pipe")
        Path(destination).write_text(key)


def test_a_benchmark_stages_s3_observations_and_its_years_of_model_files(
    tmp_path: Path, almanac_modules
) -> None:
    module = _load_modal_app()
    fs = _FakeS3(
        [
            "open-data/obs/1999.nc",
            "open-data/obs/2005.nc",
            "open-data/model/m_1999.nc",
            "open-data/model/m_2005.nc",
            "open-data/model/sub/m_2006.nc",
        ]
    )
    module._s3_filesystem = lambda: fs
    local_obs, local_model = tmp_path / "obs", tmp_path / "model"
    local_obs.mkdir()
    local_model.mkdir()
    config = {
        "obs_dir": "s3://open-data/obs",
        "model_dir": "s3://open-data/model/",
        "romp_params": {"start_date": "2005-05-01", "end_date": "2006-07-31"},
        "model_config": {"file_pattern": "m_{}.nc"},
    }

    module._stage_benchmark_inputs(None, config, local_obs, local_model)

    assert sorted(p.name for p in local_obs.iterdir()) == ["1999.nc", "2005.nc"]
    assert [p.name for p in local_model.iterdir()] == ["m_2005.nc"]


def test_an_s3_file_that_fails_to_download_stops_the_run(tmp_path: Path) -> None:
    module = _load_modal_app()
    fs = _FakeS3(["open-data/model/2005.nc"], broken=frozenset({"2005.nc"}))

    with pytest.raises(RuntimeError, match=r"1 model file\(s\): 2005\.nc: Broken pipe"):
        module._stage_s3_prefix(fs, "s3://open-data/model", tmp_path, "model")


def test_romp_env_parity_with_render_romp_config(tmp_path: Path, almanac_modules) -> None:
    from ai_almanac.server.services.romp import render_romp_config

    module = _load_modal_app()
    config = {
        "model_name": "aifs",
        "obs_dir": "/data/obs",
        "model_dir": "/data/aifs",
        "ref_model": "ECMWF",
        "ref_model_dir": "gs://bucket/ecmwf",
        "dataset_config": {
            "source_name": "CHIRPS",
            "obs_file_pattern": "chirps_{}.nc",
            "obs_var": "precip",
            "unit_cvt": 1.0,
        },
        "model_config": {
            "file_pattern": "aifs_{}.nc",
            "model_var": "tp",
            "unit_cvt": 1000.0,
            "start_date": "2019-05-01",
            "end_date": "2024-07-31",
        },
        "ref_model_config": {
            "file_pattern": "ecmwf_{}.nc",
            "model_var": "pr",
            "unit_cvt": 86400.0,
            "forecast_dims": {"init_time": "time", "step": "lead_time", "member": "number"},
        },
        "romp_params": {
            "start_date": "2019-05-01",
            "end_date": "2024-07-31",
            "max_forecast_day": 45,
            "years": [2019, 2021, 2024],
            "years_clim": [2000, 2001, 2002],
            "onset_percentage_threshold": 0.65,
            "mok": "05-15",
            "fallback_date": "04-10",
            "thresh_var": "onset_thresh",
            "ref_model_source_id": "src-ecmwf",
            "members": "11",
            "probabilistic": True,
        },
    }

    local_obs, local_model, local_out, local_fig = module._stage_paths(tmp_path)
    local_ref = tmp_path / "ref_model"
    env = module._romp_env(
        config, local_obs, local_model, local_out, local_fig, local_ref_model=local_ref
    )

    ns: dict = {}
    exec(render_romp_config(config, local_out, local_fig), {}, ns)

    assert float(env["ROMP_OBS_UNIT_CVT"]) == ns["obs_unit_cvt"] == 1.0
    assert float(env["ROMP_REF_MODEL_UNIT_CVT"]) == ns["ref_model_unit_cvt"] == 86400.0
    assert env["ROMP_REF_MODEL_VAR"] == ns["ref_model_var"] == "pr"
    assert env["ROMP_REF_MODEL_FILE_PATTERN"] == ns["ref_model_file_pattern"] == "ecmwf_{}.nc"
    assert env["ROMP_REF_MODEL"] == ns["ref_model"] == "ECMWF"
    assert env["ROMP_REF_MODEL_DIR"] == str(local_ref)
    import json

    assert (
        json.loads(env["ROMP_REF_MODEL_DIMS"])
        == ns["ref_model_dims"]
        == {
            "init_time": "time",
            "step": "lead_time",
            "member": "number",
        }
    )
    assert "ROMP_REF_MODEL_SOURCE_ID" not in env
    assert env["ROMP_YEARS"] == "2019,2021,2024"
    assert env["ROMP_YEARS_CLIM"] == "2000,2001,2002"
    assert env["ROMP_VERIFICATION_WINDOW_LIST"] == "1,15 16,30 31,45"
    assert env["ROMP_TOLERANCE_DAYS_LIST"] == "3,5,5"
    assert env["ROMP_DAY_BINS"] == "1,5 6,10 11,15 16,20 21,25 26,30 31,35 36,40 41,45"
    assert float(env["ROMP_ONSET_PERCENTAGE_THRESHOLD"]) == ns["onset_percentage_threshold"] == 0.65
    assert env["ROMP_MOK"] == "05-15"
    assert env["ROMP_FALLBACK_DATE"] == "04-10"
    assert env["ROMP_THRESH_VAR"] == ns["thresh_var"] == "onset_thresh"


def test_stage_benchmark_inputs_stages_ref_model_when_distinct_from_obs(
    tmp_path: Path, monkeypatch, almanac_modules
) -> None:
    from google.cloud.storage import transfer_manager

    downloads: list[tuple[str, list[str]]] = []

    def download_many_to_path(bucket, names, destination_directory, blob_name_prefix="", **kwargs):
        downloads.append((blob_name_prefix, list(names)))
        return [None for _ in names]

    monkeypatch.setattr(transfer_manager, "download_many_to_path", download_many_to_path)
    module = _load_modal_app()

    class _RoutingClient:
        def list_blobs(self, bucket_name: str, prefix: str, delimiter: str):
            from types import SimpleNamespace

            files = {
                "obs/": ["2020.nc"],
                "aifs/": ["aifs_2020.nc"],
                "ecmwf/": ["ecmwf_2020.nc"],
            }
            return [SimpleNamespace(name=prefix + name) for name in files.get(prefix, [])]

        def bucket(self, bucket_name: str):
            return bucket_name

    local_obs, local_model, _, _ = module._stage_paths(tmp_path)
    config = {
        "obs_dir": "gs://bucket/obs",
        "model_dir": "gs://bucket/aifs",
        "ref_model_dir": "gs://bucket/ecmwf",
        "model_config": {"file_pattern": "aifs_{}.nc"},
        "ref_model_config": {"file_pattern": "ecmwf_{}.nc"},
        "romp_params": {"start_date": "2020-05-01", "end_date": "2020-07-31"},
    }

    local_ref = module._stage_benchmark_inputs(_RoutingClient(), config, local_obs, local_model)

    assert local_ref == tmp_path / "ref_model"
    assert ("ecmwf/", ["ecmwf_2020.nc"]) in downloads
    assert ("aifs/", ["aifs_2020.nc"]) in downloads


def test_romp_env_skips_default_schedule_when_max_forecast_day_under_15(
    tmp_path: Path, almanac_modules
) -> None:
    module = _load_modal_app()
    config = {"model_name": "m", "romp_params": {"max_forecast_day": 10}}

    env = module._romp_env(config, *module._stage_paths(tmp_path))

    assert "ROMP_VERIFICATION_WINDOW_LIST" not in env
    assert "ROMP_TOLERANCE_DAYS_LIST" not in env
    assert "ROMP_DAY_BINS" not in env
    assert "ROMP_REF_MODEL_DIMS" not in env


def test_romp_env_keeps_explicit_windows_when_max_forecast_day_under_15(
    tmp_path: Path, almanac_modules
) -> None:
    module = _load_modal_app()
    config = {
        "model_name": "m",
        "romp_params": {
            "max_forecast_day": 10,
            "verification_window_list": [[1, 5], [6, 10]],
        },
    }

    env = module._romp_env(config, *module._stage_paths(tmp_path))

    assert env["ROMP_VERIFICATION_WINDOW_LIST"] == "1,5 6,10"
    assert env["ROMP_TOLERANCE_DAYS_LIST"] == "3,5"
    assert "ROMP_DAY_BINS" not in env
