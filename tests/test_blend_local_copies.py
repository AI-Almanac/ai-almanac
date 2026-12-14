"""Blends and blend-scored forecasts on this computer read cloud sources from copies on disk."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_almanac.envs.blend_entrypoint import _observation_files
from ai_almanac.server.services import cloud_inputs, job_workload
from tests.range_read_fs import cloud_objects_over

_TESTDATA = Path(__file__).parents[1] / "testdata" / "ethiopia"


def _blend_config() -> dict:
    return {
        "job_type": "blend",
        "obs_dir": "s3://open-data/obs",
        "obs_file_pattern": "{}.nc",
        "model_names": ["fuxi"],
        "model_files": {"fuxi": ["gs://bucket/fuxi/1999.nc", "gs://bucket/fuxi/2000.nc"]},
    }


@pytest.fixture
def cloud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Serves the Ethiopia fixtures from s3://open-data/obs and gs://bucket/fuxi; returns
    the folder local copies are kept under."""
    fs = cloud_objects_over(_TESTDATA / "obs", "s3://open-data/obs")
    fs.objects |= cloud_objects_over(_TESTDATA / "fuxi", "gs://bucket/fuxi").objects
    monkeypatch.setattr(cloud_inputs.object_store, "filesystem", lambda scheme: fs)
    copies = tmp_path / "copies"
    monkeypatch.setattr(cloud_inputs, "cache_dir", lambda: copies)
    monkeypatch.setattr(job_workload, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(job_workload, "get_storage", lambda: _LocalStorage(tmp_path / "job"))
    monkeypatch.setattr(job_workload, "_stream_process", lambda process: None)
    return copies


class _LocalStorage:
    is_local = True

    def __init__(self, root: Path) -> None:
        self.root = root

    def job_output_uri(self, job_id: str) -> tuple[str, str]:
        (self.root / "output").mkdir(parents=True, exist_ok=True)
        return str(self.root / "output"), str(self.root / "figure")


def _assert_read_from_copies(config: dict, copies: Path) -> None:
    obs_dir = Path(config["obs_dir"])
    assert obs_dir.is_relative_to(copies)
    assert sorted(p.name for p in obs_dir.iterdir()) == ["1998.nc", "1999.nc", "2000.nc"]
    model_files = [Path(path) for path in config["model_files"]["fuxi"]]
    assert all(path.is_relative_to(copies) for path in model_files)
    assert [path.read_bytes() for path in model_files] == [
        (_TESTDATA / "fuxi" / name).read_bytes() for name in ("1999.nc", "2000.nc")
    ]


def test_a_local_blend_reads_cloud_inputs_from_copies(
    cloud: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_workload, "blending_env_dir", lambda: tmp_path / "env")
    monkeypatch.setattr(job_workload, "blending_pixi_run", lambda args, env: None)

    job_workload._run_blend("job-1", _blend_config())

    _assert_read_from_copies(
        json.loads((tmp_path / "job" / "blend-config.json").read_text()), cloud
    )


def test_a_local_forecast_scores_against_copies_of_its_blends_cloud_inputs(
    cloud: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_workload, "_group_forecast_models_by_env", lambda config: {})
    monkeypatch.setattr(job_workload, "_score_in_blending_env", lambda *args: None)
    monkeypatch.setattr(job_workload, "_publish_season_maps", lambda *args: None)
    monkeypatch.setattr(job_workload, "_mark_trajectory_coverage", lambda config: None)

    job_workload._run_forecast(
        "job-2", {"job_type": "forecast", "blend_config_snapshot": _blend_config()}
    )

    config = json.loads((tmp_path / "job" / "forecast-config.json").read_text())
    _assert_read_from_copies(config["blend_config_snapshot"], cloud)


def test_a_local_blend_reads_only_observations_matching_their_pattern(tmp_path: Path) -> None:
    for name in ("chirps_1999.nc", "chirps_2000.nc", "imd_1999.nc", "chirps_notes.txt"):
        (tmp_path / name).write_bytes(b"")

    patterned = _observation_files({"obs_dir": str(tmp_path), "obs_file_pattern": "chirps_{}.nc"})
    saved_before_patterns = _observation_files({"obs_dir": str(tmp_path)})

    assert [path.name for path in patterned] == ["chirps_1999.nc", "chirps_2000.nc"]
    assert [path.name for path in saved_before_patterns] == [
        "chirps_1999.nc",
        "chirps_2000.nc",
        "imd_1999.nc",
    ]
