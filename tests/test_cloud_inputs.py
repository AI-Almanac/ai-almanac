"""Local benchmark runs score cloud-hosted sources from copies on disk."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ai_almanac.server.services import cloud_inputs
from tests.range_read_fs import cloud_objects_over, serve_cloud_objects

_TESTDATA = Path(__file__).parents[1] / "testdata" / "ethiopia"


@pytest.fixture
def copies_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cloud_inputs, "cache_dir", lambda: tmp_path)
    return tmp_path


def _config(obs_dir: str, model_dir: str) -> dict:
    return {
        "obs_dir": obs_dir,
        "model_dir": model_dir,
        "model_name": "fuxi",
        "romp_params": {"start_date": "1999-05-01", "end_date": "1999-07-31"},
    }


def test_cloud_folders_are_replaced_by_local_copies_of_the_scored_files(
    copies_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fs = cloud_objects_over(_TESTDATA / "obs", "s3://open-data/obs")
    fs.objects |= cloud_objects_over(_TESTDATA / "fuxi", "s3://open-data/fuxi").objects
    monkeypatch.setattr(cloud_inputs.object_store, "filesystem", lambda scheme: fs)

    local = cloud_inputs.with_local_copies(_config("s3://open-data/obs", "s3://open-data/fuxi"))

    obs_dir, model_dir = Path(local["obs_dir"]), Path(local["model_dir"])
    assert obs_dir.is_relative_to(copies_root) and model_dir.is_relative_to(copies_root)
    assert sorted(p.name for p in obs_dir.iterdir()) == sorted(
        p.name for p in (_TESTDATA / "obs").glob("*.nc")
    )
    assert [p.name for p in model_dir.iterdir()] == ["1999.nc"]
    assert (model_dir / "1999.nc").read_bytes() == (_TESTDATA / "fuxi" / "1999.nc").read_bytes()
    assert local["model_name"] == "fuxi"


def test_unchanged_copies_are_reused_by_later_runs(
    copies_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fs = serve_cloud_objects(monkeypatch, _TESTDATA / "fuxi", "gs://bucket/fuxi")
    config = _config("/data/obs", "gs://bucket/fuxi")

    cloud_inputs.with_local_copies(config)
    cloud_inputs.with_local_copies(config)

    assert fs.downloads == ["bucket/fuxi/1999.nc"]


def test_a_replaced_object_is_copied_again_even_at_the_same_size(
    copies_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "1999.nc").write_bytes(b"first")
    fs = serve_cloud_objects(monkeypatch, archive, "s3://bucket/model")
    config = _config("/data/obs", "s3://bucket/model")
    cloud_inputs.with_local_copies(config)

    (archive / "1999.nc").write_bytes(b"fixed")
    os.utime(archive / "1999.nc", (2_000_000_000, 2_000_000_000))
    local = cloud_inputs.with_local_copies(config)

    assert len(fs.downloads) == 2
    assert (Path(local["model_dir"]) / "1999.nc").read_bytes() == b"fixed"


def test_local_folders_are_left_as_they_are(copies_root: Path) -> None:
    config = _config("/data/obs", "/data/fuxi")

    assert cloud_inputs.with_local_copies(config) == config
