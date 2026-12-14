"""Blend runs stage per-year files from gs:// or s3://, then process only the files
the intermediates cache doesn't already hold."""

from __future__ import annotations

import functools
import importlib.util
from collections import Counter
from pathlib import Path

import pytest

_APP_PATH = Path(__file__).parents[1] / "modal" / "blending_app.py"


@functools.cache
def _load_blending_app():
    spec = importlib.util.spec_from_file_location("almanac_blending_app", _APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Blob:
    def __init__(self, store: dict[str, bytes], bucket: str, name: str) -> None:
        self._store, self._key, self.name = store, f"{bucket}/{name}", name

    def exists(self) -> bool:
        return self._key in self._store

    def download_to_filename(self, path: str) -> None:
        Path(path).write_bytes(self._store[self._key])


class _Client:
    def __init__(self, store: dict[str, bytes]) -> None:
        self._store = store

    def bucket(self, bucket: str):
        store = self._store

        class _Bucket:
            def blob(self, name: str) -> _Blob:
                return _Blob(store, bucket, name)

        return _Bucket()


def test_staging_downloads_every_year_file_under_its_own_name(tmp_path: Path) -> None:
    app = _load_blending_app()
    store = {f"data/models/india/aifs/{year}.nc": str(year).encode() for year in range(1990, 2010)}
    uris = [f"gs://{key}" for key in store]

    count = app._stage_uris(_Client(store), uris, tmp_path, "forecast aifs")

    assert count == len(uris)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {
        Path(key).name: content for key, content in store.items()
    }


def test_staging_fails_loudly_when_a_year_file_is_missing(tmp_path: Path) -> None:
    app = _load_blending_app()
    store = {"data/aifs/2000.nc": b"2000"}
    uris = ["gs://data/aifs/2000.nc", "gs://data/aifs/2001.nc"]

    with pytest.raises(FileNotFoundError, match="2001.nc"):
        app._stage_uris(_Client(store), uris, tmp_path, "forecast aifs")


class _ListingClient(_Client):
    """A GCS client over `store` that also lists a folder's direct children."""

    def __init__(self, store: dict[str, bytes], broken: frozenset[str] = frozenset()) -> None:
        super().__init__(store)
        self._broken = broken

    def list_blobs(self, bucket: str, prefix: str, delimiter: str):
        return [
            _NamedBlob(key.removeprefix(f"{bucket}/"))
            for key in self._store
            if key.startswith(f"{bucket}/{prefix}")
            and "/" not in key[len(bucket) + 1 + len(prefix) :]
        ]

    def bucket(self, bucket: str):
        store, broken = self._store, self._broken

        class _Bucket:
            def blob(self, name: str) -> _Blob:
                blob = _Blob(store, bucket, name)
                if Path(name).name in broken:
                    blob.download_to_filename = _broken_pipe
                return blob

        return _Bucket()


def _broken_pipe(path: str) -> None:
    raise ConnectionError("Broken pipe")


class _FakeS3:
    """An anonymous s3fs stand-in serving `objects` (keys without the s3:// prefix)."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def find(self, prefix: str, maxdepth: int):
        return [key for key in self.objects if key.rpartition("/")[0] == prefix]

    def get_file(self, key: str, destination: str) -> None:
        if key not in self.objects:
            raise FileNotFoundError(key)
        Path(destination).write_bytes(self.objects[key])


def test_s3_model_files_and_observations_are_staged_from_public_buckets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _load_blending_app()
    fs = _FakeS3(
        {
            "open-data/obs/chirps_2019.nc": b"obs 2019",
            "open-data/obs/chirps_2020.nc": b"obs 2020",
            "open-data/obs/README.txt": b"notes",
            "open-data/aifs/aifs_2019_daily.nc": b"aifs 2019",
        }
    )
    monkeypatch.setattr(app, "_s3_filesystem", lambda: fs)
    obs_local, model_local = tmp_path / "obs", tmp_path / "aifs"
    obs_local.mkdir()
    model_local.mkdir()
    config = {"obs_dir": "s3://open-data/obs", "obs_file_pattern": "chirps_{}.nc"}

    app._stage_observations(None, config, obs_local)
    app._stage_uris(None, ["s3://open-data/aifs/aifs_2019_daily.nc"], model_local, "forecast aifs")

    assert sorted(path.name for path in obs_local.iterdir()) == ["chirps_2019.nc", "chirps_2020.nc"]
    assert (model_local / "aifs_2019_daily.nc").read_bytes() == b"aifs 2019"
    with pytest.raises(FileNotFoundError, match="aifs_2020_daily.nc"):
        app._stage_uris(None, ["s3://open-data/aifs/aifs_2020_daily.nc"], model_local, "aifs")


def test_only_observation_files_matching_the_pattern_are_staged(tmp_path: Path) -> None:
    app = _load_blending_app()
    store = {
        "data/obs/imd_1999.nc": b"1999",
        "data/obs/imd_2000.nc": b"2000",
        "data/obs/chirps_1999.nc": b"other dataset",
        "data/obs/old/imd_1998.nc": b"1998",
    }
    config = {"obs_dir": "gs://data/obs", "obs_file_pattern": "imd_{}.nc"}

    app._stage_observations(_ListingClient(store), config, tmp_path)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["imd_1999.nc", "imd_2000.nc"]


def test_a_blend_saved_without_an_observation_pattern_stages_the_whole_folder(
    tmp_path: Path,
) -> None:
    app = _load_blending_app()
    store = {"data/obs/1999.nc": b"1999", "data/obs/notes.txt": b"notes"}

    app._stage_observations(_ListingClient(store), {"obs_dir": "gs://data/obs"}, tmp_path)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["1999.nc", "notes.txt"]


def test_a_failed_observation_download_fails_the_run(tmp_path: Path) -> None:
    app = _load_blending_app()
    store = {f"data/obs/{year}.nc": str(year).encode() for year in (1999, 2000, 2001)}
    client = _ListingClient(store, broken=frozenset({"2000.nc"}))

    with pytest.raises(ConnectionError, match="Broken pipe"):
        app._stage_observations(client, {"obs_dir": "gs://data/obs"}, tmp_path)


def test_observations_that_match_nothing_fail_the_run(tmp_path: Path) -> None:
    app = _load_blending_app()
    config = {"obs_dir": "gs://data/obs", "obs_file_pattern": "chirps_{}.nc"}

    with pytest.raises(FileNotFoundError, match="chirps_"):
        app._stage_observations(_ListingClient({"data/obs/1999.nc": b""}), config, tmp_path)


def test_cached_parts_only_compute_cache_misses_and_keep_file_order(tmp_path: Path) -> None:
    app = _load_blending_app()
    cache_dir = str(tmp_path / "cache")
    paths = [tmp_path / f"{year}.nc" for year in (2001, 2002, 2003)]
    keys = [{"file": path.name} for path in paths]
    app._cached_pickle(cache_dir, "obs", keys[1], lambda: "cached 2002")
    computed: list[str] = []

    def process(path: Path, context: dict) -> str:
        computed.append(path.name)
        return f"{context['label']} {path.stem}"

    results = app._cached_parts(cache_dir, "obs", keys, paths, process, {"label": "fresh"}, 1)

    assert results == [("fresh 2001", False), ("cached 2002", True), ("fresh 2003", False)]
    assert computed == ["2001.nc", "2003.nc"]
    rerun = app._cached_parts(cache_dir, "obs", keys, paths, process, {"label": "fresh"}, 1)
    assert all(was_cached for _, was_cached in rerun)
    assert computed == ["2001.nc", "2003.nc"]


class _CountingCacheBucket:
    """An in-memory GCS bucket that records every request the cache makes."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.requests: list[str] = []

    def list_blobs(self, bucket: str, prefix: str):
        self.requests.append("list")
        return [_NamedBlob(name) for name in self.objects if name.startswith(prefix)]

    def bucket(self, bucket: str):
        outer = self

        class _Bucket:
            def blob(self, name: str):
                return _CountingBlob(outer, name)

        return _Bucket()


class _NamedBlob:
    def __init__(self, name: str) -> None:
        self.name = name


class _CountingBlob:
    def __init__(self, bucket: _CountingCacheBucket, name: str) -> None:
        self._bucket, self.name = bucket, name

    def exists(self) -> bool:
        self._bucket.requests.append("exists")
        return self.name in self._bucket.objects

    def download_as_bytes(self) -> bytes:
        self._bucket.requests.append("download")
        return self._bucket.objects[self.name]

    def upload_from_string(self, data: bytes) -> None:
        self._bucket.requests.append("upload")
        self._bucket.objects[self.name] = data


def test_a_cached_season_costs_one_listing_not_a_lookup_per_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _load_blending_app()
    bucket = _CountingCacheBucket()
    monkeypatch.setattr(app, "_cache_gcs_client", bucket)
    cache_dir = "gs://data/blend-intermediates"
    paths = [tmp_path / f"{year}.nc" for year in range(2000, 2010)]
    keys = [{"file": path.name} for path in paths]

    def process(path: Path, context: dict) -> str:
        return f"part {path.stem}"

    first = list(app._iter_cached_parts(cache_dir, "fc", keys, paths, process, {}, 3))
    bucket.requests.clear()
    rerun = list(app._iter_cached_parts(cache_dir, "fc", keys, paths, process, {}, 3))

    assert [was_cached for _, was_cached in first] == [False] * len(paths)
    assert rerun == [(f"part {path.stem}", True) for path in paths]
    assert Counter(bucket.requests) == {"list": 1, "download": len(paths)}


def test_parts_run_in_order_when_workers_cannot_import_the_module(tmp_path: Path) -> None:
    app = _load_blending_app()  # synthetic module name, as the local runner loads it
    paths = [tmp_path / "b.nc", tmp_path / "a.nc"]

    result = app._map_parts(lambda path, ctx: (path.name, ctx), paths, "ctx", workers=4)

    assert result == [("b.nc", "ctx"), ("a.nc", "ctx")]


def test_a_failing_worker_fails_the_whole_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Imported by its real name, as in the Modal container, so spawned workers
    # can re-import it and the process pool is actually used.
    import sys

    monkeypatch.syspath_prepend(str(_APP_PATH.parent))
    import blending_app

    missing = [tmp_path / "missing-1.nc", tmp_path / "missing-2.nc"]
    try:
        with pytest.raises(Exception):  # noqa: B017 - any worker error must surface
            blending_app._map_parts(blending_app._process_obs_part, missing, {}, workers=2)
    finally:
        sys.modules.pop("blending_app", None)


def test_registered_dims_are_renamed_to_the_names_blending_reads() -> None:
    app = _load_blending_app()
    base = {"input": {}, "dimensions": {"rename": {"day": "day", "number": "number"}}}
    dims = {
        "init_time": "time",
        "step": "prediction_timedelta_daily",
        "member": "realization",
        "lat": "latitude",
        "lon": "longitude",
    }

    renames = app._forecast_spec_for(base, dims)["dimensions"]["rename"]

    assert renames["prediction_timedelta_daily"] == "day"
    assert renames["realization"] == "number"
    assert renames["latitude"] == "lat"
    assert renames["day"] == "day"  # the shared renames still apply
    # A source registered without dims reads with the shared spec unchanged.
    assert app._forecast_spec_for(base, None) is base


def test_only_cells_with_enough_observed_onset_years_are_blendable() -> None:
    import pandas as pd

    app = _load_blending_app()
    obs_wide = pd.DataFrame(
        {
            "id": ["land", "land", "land", "edge", "edge", "edge", "sea", "sea"],
            "year": [2010, 2011, 2012, 2010, 2011, 2012, 2010, 2011],
            "onset_day": [150, 160, 155, 150, None, 158, None, None],
        }
    )

    assert app._blendable_ids(obs_wide, min_onset_years=3) == {"land"}
    assert app._blendable_ids(obs_wide, min_onset_years=2) == {"land", "edge"}


def test_a_record_too_short_for_any_cell_to_blend_is_rejected_by_name() -> None:
    import pandas as pd

    app = _load_blending_app()
    # Three years of onsets everywhere, against the default ten-year minimum.
    obs_wide = pd.DataFrame(
        {"id": ["a", "a", "a"], "year": [1998, 1999, 2000], "onset_day": [40, 50, 45]}
    )

    with pytest.raises(ValueError, match="min_onset_years=10.*most onset years in any cell=3"):
        app._blendable_ids(obs_wide, min_onset_years=10)


def test_spread_needs_two_members_with_values_at_one_cell_and_start_date() -> None:
    import numpy as np
    import pandas as pd

    app = _load_blending_app()
    deterministic = pd.DataFrame({"id": ["a"], "time": [1], "rain_day_1": [2.0]})
    one_member_each = pd.DataFrame(
        {"id": ["a", "a"], "time": [1, 1], "number": [0, 1], "rain_day_1": [2.0, np.nan]}
    )
    two_members = one_member_each.assign(rain_day_1=[2.0, 3.0])

    assert not app._has_spread(deterministic)
    assert not app._has_spread(one_member_each)
    assert app._has_spread(two_members)


def test_spread_found_only_outside_the_kept_cells_still_adds_rain_sd() -> None:
    import pandas as pd

    app = _load_blending_app()
    summary = app._ForecastSummary()
    # The trimmed part carries no spread values, but the file had spread elsewhere.
    trimmed = pd.DataFrame({"id": ["land"], "year": [2012], "forecast_rain_sd_day_1": [None]})
    summary.add({"wide": trimmed, "member_counts": [], "has_spread": True})

    has_spread = summary.manifest()["has_spread"]
    daily = app._forecast_family_conf(45, has_spread)["daily"]

    assert has_spread
    assert "forecast_rain_sd" in [column["col"] for column in daily]


def _install_order_keeping_combine_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand-ins for onset_blending's combine readers (not installed in CI).

    Like the real read_and_format_climatology_wide / format_forecast_family,
    they keep each table's rows in file order and the climatology's index, which
    is what the year-by-year combine relies on to restore the one-shot order.
    """
    import sys
    import types

    import pandas as pd

    def read_and_format_climatology_wide(path, out_prefix="clim_p_onset"):
        table = pd.read_pickle(path)
        renames = {"predicted_prob_day_1": f"{out_prefix}_day_1"}
        return table[["id", "time", "year", "predicted_prob_day_1"]].rename(columns=renames)

    def format_forecast_family(name, conf):
        start, _, end = conf["sources"][0]["years"].partition(":")
        table = pd.concat([pd.read_pickle(s["file"]) for s in conf["sources"]], ignore_index=True)
        table = table[table["year"].between(int(start), int(end))]
        keys = ["id", "time", "year"]
        return {
            "daily": table[[*keys, "predicted_prob_day_1"]].rename(
                columns={"predicted_prob_day_1": f"{name}_p_onset_day_1"}
            ),
            "constants": table[[*keys, "onset_thresh"]].rename(
                columns={"onset_thresh": f"{name}_onset_thresh"}
            ),
        }

    utils = types.ModuleType("python.prepare_data.combine_forecasts_utils")
    utils.read_and_format_climatology_wide = read_and_format_climatology_wide
    utils.format_forecast_family = format_forecast_family
    monkeypatch.setitem(sys.modules, "python", types.ModuleType("python"))
    monkeypatch.setitem(sys.modules, "python.prepare_data", types.ModuleType("python.prepare_data"))
    monkeypatch.setitem(sys.modules, "python.prepare_data.combine_forecasts_utils", utils)


def test_year_by_year_combine_matches_combining_all_years_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import date

    import pandas as pd

    _install_order_keeping_combine_readers(monkeypatch)
    app = _load_blending_app()
    years = [2012, 2013]
    # Climatology order puts cell "c2" before "c1"; forecasts arrive id-sorted.
    keys = [
        (cell, date(year, 5, day), year)
        for cell in ("c2", "c1")
        for year in years
        for day in (1, 5, 9)
    ]
    clim = pd.DataFrame(keys, columns=["id", "time", "year"]).assign(
        predicted_prob_day_1=[n / 100 for n in range(len(keys))]
    )
    truth = pd.DataFrame(
        {
            "id": ["c1", "c1", "c2", "c2"],
            "year": [2012, 2013, 2012, 2013],
            "true_onset_day": [5, None, 9, 1],
            # Issues after the onset are trimmed: c1's May 9 2012, c2's May 5 and 9 2013.
            "true_onset_date": [date(2012, 5, 5), pd.NaT, date(2012, 5, 9), date(2013, 5, 1)],
        }
    )
    part_paths = {}
    for model in ("aifs", "graphcast"):
        part_paths[model] = []
        for year in years:
            part = (
                clim[clim["year"] == year]
                .sort_values("id")[["id", "time", "year"]]
                .assign(predicted_prob_day_1=0.5, onset_thresh=20.0)
            )
            path = tmp_path / f"{model}_{year}.pkl"
            part.to_pickle(path)
            part_paths[model].append(path)
    confs = {model: app._forecast_family_conf(45, has_spread=False) for model in part_paths}

    def combine(partitions: list[list[int]], name: str) -> list[Path]:
        out = tmp_path / name
        out.mkdir()
        clim_paths = app._write_year_slices(clim, out, "conditional", partitions)
        unc_paths = app._write_year_slices(clim, out, "unconditional", partitions)
        results = []
        for index, part_years in enumerate(partitions):
            model_paths = {
                model: [p for p, year in zip(paths, years, strict=True) if year in part_years]
                for model, paths in part_paths.items()
            }
            frame = app._combine_partition(
                part_years,
                clim_paths[index],
                unc_paths[index],
                model_paths,
                confs,
                truth,
                "inner",
                True,
            )
            result_path = out / f"combined_{index}.pkl"
            frame.to_pickle(result_path)
            results.append(result_path)
        return results

    one_shot = app._assemble_combined(combine([years], "all"), restore_clim_order=False)
    by_year = app._assemble_combined(combine([[2012], [2013]], "yearly"), restore_clim_order=True)

    pd.testing.assert_frame_equal(by_year, one_shot, check_exact=True)
    assert by_year["id"].tolist()[:3] == ["c2", "c2", "c2"]  # climatology order, not id order
    assert len(by_year) == len(keys) - 3  # the post-onset issues were trimmed


def test_ensemble_sized_files_are_processed_fewer_at_a_time() -> None:
    app = _load_blending_app()
    budget = 48 * 2**30
    deterministic = [37_442_250] * 3  # one India 0.25° AIFS v2 year: ~0.7 GB to process
    ensemble = [973_498_500] * 3  # the same grid with 26 members: ~17.5 GB

    at_once = app._part_workers(deterministic, workers=4, memory_budget_bytes=budget)
    ensemble_at_once = app._part_workers(ensemble, workers=4, memory_budget_bytes=budget)

    assert at_once == 4
    assert 1 <= ensemble_at_once < at_once
    assert app._part_workers([10**13], workers=4, memory_budget_bytes=budget) == 1
    assert app._part_workers(ensemble, workers=4, memory_budget_bytes=None) == 4


def test_a_large_weekly_table_trains_with_fewer_cv_workers() -> None:
    app = _load_blending_app()
    budget = 48 * 2**30

    small = app._training_cores(500 * 2**20, cores=4, memory_budget_bytes=budget)
    large = app._training_cores(4 * 2**30, cores=4, memory_budget_bytes=budget)

    assert small == 4
    assert 1 <= large < small
    # A table too big for even one fold worker trains its folds serially.
    assert app._training_cores(40 * 2**30, cores=4, memory_budget_bytes=budget) == 1
    assert app._training_cores(40 * 2**30, cores=4, memory_budget_bytes=None) == 4


def _row_local_connect(spec: dict):
    """A stand-in for make_cv_rds_from_daylevel: weekly columns from each row alone."""
    import pandas as pd

    raw = pd.read_pickle(spec["input_rds"])
    weekly = pd.DataFrame(
        {
            "id": raw["id"].to_numpy(),
            "year": raw["year"].to_numpy(),
            "week1": raw[["day_1", "day_2"]].sum(axis=1).to_numpy(),
            "outcome": raw["onset"].astype(str).where(raw["onset"].notna(), None).to_numpy(),
        }
    )
    weekly.attrs["rain_horizons"] = {"aifs": spec["day_max"]}
    pd.to_pickle(weekly, spec["output_rds"])
    return weekly


def test_connecting_in_row_chunks_matches_a_one_shot_connect(tmp_path: Path) -> None:
    import pandas as pd

    app = _load_blending_app()
    combined = pd.DataFrame(
        {
            "id": [f"c{i % 7}" for i in range(50)],
            "year": [2000 + i % 3 for i in range(50)],
            "day_1": [float(i) for i in range(50)],
            "day_2": [0.5 * i for i in range(50)],
            "onset": [None if i % 4 else f"week{i % 3}" for i in range(50)],
        }
    )
    one_shot_input = tmp_path / "combined.pkl"
    combined.to_pickle(one_shot_input)
    spec = {"day_max": 28}
    one_shot = _row_local_connect(
        {**spec, "input_rds": str(one_shot_input), "output_rds": str(tmp_path / "weekly.pkl")}
    )
    row_bytes = int(combined.memory_usage(deep=True).sum()) // len(combined)

    chunk_paths = app._write_row_chunks(combined, tmp_path / "chunks", chunk_bytes=8 * row_bytes)
    chunked = app._connect_in_chunks(_row_local_connect, spec, chunk_paths)

    assert len(chunk_paths) == 7
    pd.testing.assert_frame_equal(chunked, one_shot, check_exact=True)
    assert chunked.attrs == one_shot.attrs
    assert not list((tmp_path / "chunks").iterdir())  # chunk inputs and outputs are cleaned up
