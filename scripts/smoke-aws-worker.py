"""Offline CPU image smoke test. See docs/aws-batch.md for the Docker invocation."""

from __future__ import annotations

import io
import os
import shutil
from datetime import date
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import xarray as xr

from ai_almanac.envs import blend_entrypoint

FIXTURES = Path("/fixtures/ethiopia")
WORK = Path("/tmp/smoke")
OBS = "gs://fixtures/obs"
MODEL = "s3://fixtures/fuxi"


class Blob:
    """Use local scratch disk for the worker's GCS reads and writes."""

    def __init__(self, path):
        self.path = path

    def upload_from_filename(self, source):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, self.path)

    def download_to_filename(self, destination):
        shutil.copyfile(self.path, destination)

    def upload_from_string(self, text, **kwargs):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text)


class Storage:
    def bucket(self, name):
        return SimpleNamespace(blob=lambda key: Blob(WORK / name / key))


def publish(config):
    from ai_almanac.server.services import aws_worker
    from ai_almanac.server.services.aws_manifest import Manifest

    job_id = uuid4()
    data = Manifest(version=1, job_id=job_id, config=config, rollouts=[]).model_dump_json().encode()
    s3 = SimpleNamespace(get_object=lambda **kwargs: {"Body": io.BytesIO(data)})
    aws_worker.run(
        config.get("job_type", "benchmark"), str(job_id), sha256(data).hexdigest(), s3, Storage()
    )
    root = WORK / "outputs" / str(job_id)
    assert "Work complete" in (root / "run.log").read_text()
    return root


def benchmark():
    root = publish(
        {
            "model_name": "fuxi",
            "obs_dir": OBS,
            "model_dir": MODEL,
            "romp_region": "Ethiopia",
            "dataset_config": {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"},
            "model_config": {"file_pattern": "{}.nc", "model_var": "tp", "unit_cvt": 1000},
            "romp_params": {
                "region": "Ethiopia",
                "start_date": "1998-05-02",
                "end_date": "2000-07-29",
                "start_year_clim": 1998,
                "end_year_clim": 2000,
                "max_forecast_day": 30,
                "init_days": "2,5",
                "parallel": False,
                "debug": False,
                "plot": False,
            },
        }
    )
    results = list((root / "output").glob("*.nc"))
    assert results, "No benchmark NetCDFs"
    print("Scored benchmark:", len(results), "NetCDF files")


def combine():
    # Three years cannot train a climatology, but exercise the real data builder.
    config = {
        "obs_dir": str(FIXTURES / "obs"),
        "model_names": ["fuxi"],
        "model_files": {"fuxi": [str(f) for f in sorted((FIXTURES / "fuxi").glob("*.nc"))]},
        "blend_params": {
            "min_onset_years": 1,
            "training_years": "1998,1999",
            "cv_holdout_years": "2000",
        },
        "cache_dir": str(WORK / "cache"),
    }
    table = blend_entrypoint.build_combined_table(config, blend_entrypoint._load_workflow())
    import pandas as pd

    frame = pd.read_pickle(table)
    assert len(frame) and frame["id"].nunique() == 25
    print("Built blend table:", len(frame), "rows")


def forecast():
    from ai_almanac.server.services import forecast_pipeline as pipeline

    model = pipeline.ForecastModel.parse({"id": "fuxi", "earth2studio_class": "FuXi"})
    plan = pipeline.plan_season(
        {"fuxi": (model, pipeline.ArchiveLayout.parse({}))},
        season=1998,
        season_start_month_day="05-02",
        today=date(1998, 5, 20),
        init_source="gfs",
        max_issue_dates=2,
        extent=pipeline.GlobalGrid(),
    )
    with xr.open_dataset(FIXTURES / "fuxi/1998.nc") as ds:
        for i, issue in enumerate(plan.runs[0].issue_dates):
            pipeline.write_stored_trajectory(
                WORK / "data/season-forecasts",
                plan.key(plan.runs[0]),
                issue,
                ds.tp.isel(time=i, drop=True),
            )
    root = publish(
        {"job_type": "forecast", "gcs_cache_bucket": "data", "season_plan": plan.to_dict()}
    )
    with xr.open_dataset(root / "output" / pipeline.season_output_name("fuxi")) as season:
        assert season.sizes["time"] == 2
    assert list((root / "derived").rglob("zarr.json")), "No forecast map"
    print("Published season and rainfall map")


if __name__ == "__main__":
    import sys

    if sys.argv[1] == "combine":
        combine()
        sys.exit(0)
    from range_read_fs import cloud_objects_over

    from ai_almanac.server.services import object_store
    from ai_almanac.settings import settings

    settings.gcs_data_bucket = "data"
    settings.gcs_outputs_bucket = "outputs"
    os.environ["ALMANAC_REQUEST_BUCKET"] = "requests"
    files = cloud_objects_over(FIXTURES / "obs", OBS)
    files.objects.update(cloud_objects_over(FIXTURES / "fuxi", MODEL).objects)
    object_store.filesystem = lambda scheme: files
    {"benchmark": benchmark, "forecast": forecast}[sys.argv[1]]()
