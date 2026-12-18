"""Map stores: quantized forecast fields served to the browser as Zarr v3.

Unit tests cover the encodings, grid parsing and the store layout; endpoint tests
publish a small season NetCDF and read its store back through the API.
"""

from __future__ import annotations

import asyncio
import gzip
import uuid
from pathlib import Path

import numpy as np
import pytest
import xarray as xr
import zarr
from ai_almanac_tools.maps.encoding import Encoding
from ai_almanac_tools.maps.fields import raw_forecast_fields, regular_grid
from ai_almanac_tools.maps.variables import DAILY_RAINFALL, WEEKLY_RAINFALL
from ai_almanac_tools.maps.writer import store_objects

from ai_almanac.server.services import blend_forecast
from ai_almanac.server.services.map_store import job_stores, map_builds, service
from ai_almanac.server.services.map_store.fields import IrregularGrid, onset_fields
from ai_almanac.settings import settings
from tests.helpers.records import insert_job, publish_output

_ISSUES = ["2026-06-01", "2026-06-08"]
_LATS = [9.0, 8.5]
_LONS = [38.0, 38.5, 39.0]


def _season(lats: list[float] = _LATS, lons: list[float] = _LONS) -> xr.Dataset:
    """Day d of the issue at index i rains (i + 1) * d mm, everywhere."""
    days = np.arange(46)
    rain = np.array([(i + 1) * days for i in range(len(_ISSUES))], dtype=float)
    tp = np.broadcast_to(rain[:, :, None, None], (len(_ISSUES), len(days), len(lats), len(lons)))
    return xr.Dataset(
        {"tp": (("time", "day", "lat", "lon"), tp.copy())},
        coords={
            "time": np.array(_ISSUES, dtype="datetime64[ns]"),
            "day": days,
            "lat": lats,
            "lon": lons,
        },
    )


def _unit(values: np.ndarray, enc: Encoding) -> np.ndarray:
    scaled = (np.clip(values, enc.min, enc.max) - enc.min) / (enc.max - enc.min)
    return np.sqrt(scaled) if enc.transform == "sqrt" else scaled


@pytest.mark.parametrize("transform", ["linear", "sqrt"])
@pytest.mark.parametrize("dtype", ["uint8", "uint16"])
def test_decoded_values_stay_within_half_a_code_step(transform: str, dtype: str) -> None:
    enc = Encoding(transform, -10.0, 90.0, dtype)
    values = np.random.default_rng(0).uniform(-10.0, 90.0, 10_000)

    decoded = enc.decode(enc.encode(values))

    half_step = 0.5 / (enc.top - 1)
    assert np.abs(_unit(decoded, enc) - _unit(values, enc)).max() <= half_step + 1e-9


def test_missing_values_round_trip_as_missing() -> None:
    enc = DAILY_RAINFALL.encoding

    codes = enc.encode(np.array([np.nan, 3.0]))

    assert codes[0] == 0 and codes[1] != 0
    assert np.isnan(enc.decode(codes)[0])


def test_values_beyond_the_range_saturate_instead_of_wrapping() -> None:
    enc = Encoding("linear", 0.0, 1.0)

    codes = enc.encode(np.array([-5.0, 0.0, 1.0, 7.0]))

    assert codes.tolist() == [1, 1, 255, 255]


def test_light_rain_is_kept_apart_from_dry() -> None:
    enc = DAILY_RAINFALL.encoding

    dry, drizzle = enc.decode(enc.encode(np.array([0.0, 0.1])))

    assert dry == 0.0
    assert drizzle == pytest.approx(0.1, abs=0.01)


def test_an_encoding_needs_a_range() -> None:
    with pytest.raises(ValueError):
        Encoding("linear", 1.0, 1.0)


def test_a_grid_stored_north_to_south_is_read_south_to_north() -> None:
    field = xr.DataArray([[1.0], [2.0]], coords={"lat": [9.0, 8.5], "lon": [38.0]})

    ordered = regular_grid(field, "lat", "lon")

    assert ordered["lat"].values.tolist() == [8.5, 9.0]
    assert ordered.values[:, 0].tolist() == [2.0, 1.0]


def test_an_unevenly_spaced_grid_is_refused() -> None:
    field = xr.DataArray(np.zeros((3, 1)), coords={"lat": [0.0, 0.25, 1.0], "lon": [38.0]})

    with pytest.raises(IrregularGrid):
        regular_grid(field, "lat", "lon")


def test_raw_forecast_fields_start_the_day_after_issue_and_total_lead_weeks() -> None:
    season = _season()

    fields = raw_forecast_fields(season)

    daily, weekly = fields.fields
    assert daily.steps == tuple(range(1, 46))
    assert weekly.steps == (1, 2, 3, 4)
    totals = np.array([[28, 77, 126, 175], [56, 154, 252, 350]])
    expected = np.broadcast_to(totals[:, :, None, None], (2, 4, len(_LATS), len(_LONS)))
    np.testing.assert_array_equal(weekly.data.values, expected)


def test_short_rollout_only_maps_complete_weeks(tmp_path: Path) -> None:
    path = tmp_path / "short.nc"
    _season(lats=list(range(-45, 45)), lons=list(range(180))).isel(day=slice(16)).to_netcdf(
        path, engine="h5netcdf"
    )
    with xr.open_dataset(path, engine="h5netcdf") as season:
        daily, weekly = raw_forecast_fields(season).fields
        assert daily.steps == tuple(range(1, 16))
        np.testing.assert_array_equal(weekly.data.values[0, :2, 0, 0], [28, 77])
        assert np.isnan(weekly.data.values[:, 2:]).all()


def test_a_store_reads_back_with_its_descriptors(tmp_path: Path) -> None:
    for key, data in store_objects(raw_forecast_fields(_season())).items():
        (tmp_path / key).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / key).write_bytes(data)

    root = zarr.open_group(tmp_path, mode="r")

    assert root.attrs["format"] == "almanac-fields/1"
    assert root["lat"][:].tolist() == [8.5, 9.0]
    epoch_days = np.array(_ISSUES, dtype="datetime64[D]").astype(int).tolist()
    assert root["issue"][:].tolist() == epoch_days
    tp = root["tp"]
    assert tp.attrs["step"] == {"unit": "day", "values": list(range(1, 46))}
    assert tp.attrs["encoding"]["transform"] == "sqrt"
    assert tp["0"].chunks == (1, 45, 2, 3)
    # Day 10 of the second issue rains 2 * 10 = 20 mm.
    assert DAILY_RAINFALL.encoding.decode(tp["0"][1, 9]) == pytest.approx(
        np.full((2, 3), 20.0), abs=0.5
    )
    week4 = WEEKLY_RAINFALL.encoding.decode(root["tp_week/0"][0, 3])
    assert week4 == pytest.approx(np.full((2, 3), 175.0), abs=2.5)


async def _raw_forecast(user_id: str, write=lambda p: _season().to_netcdf(p)) -> str:
    job_id = insert_job(user_id, {}, job_type="forecast")
    await publish_output(job_id, "fuxi_season_forecast.nc", write)
    return job_id


def _store_url(job_id: str) -> str:
    return f"/jobs/{job_id}/maps/v1/raw/fuxi"


@pytest.mark.asyncio
async def test_a_forecast_lists_one_map_store_per_model(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _raw_forecast(user_id)

    resp = await client.get(f"/jobs/{job_id}/maps", headers=as_new_user)

    assert resp.status_code == 200
    assert resp.json() == {
        "raw": [{"model_id": "fuxi", "url": _store_url(job_id), "variables": ["tp", "tp_week"]}],
        "onset": [],
    }


@pytest.mark.asyncio
async def test_a_map_store_is_served_and_cacheable_for_good(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _raw_forecast(user_id)

    root = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)
    chunk = await client.get(f"{_store_url(job_id)}/tp/0/c/1/0/0/0", headers=as_new_user)

    assert root.status_code == 200
    assert root.headers["content-type"] == "application/json"
    assert root.json()["attributes"]["format"] == "almanac-fields/1"
    assert "immutable" in chunk.headers["cache-control"]
    codes = np.frombuffer(gzip.decompress(chunk.content), dtype=np.uint8).reshape(45, 2, 3)
    assert DAILY_RAINFALL.encoding.decode(codes[2]) == pytest.approx(np.full((2, 3), 6.0), abs=0.2)


@pytest.mark.asyncio
async def test_a_map_store_is_built_once_and_kept(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services.storage import get_storage

    builds: list[str] = []
    write = service._write_store
    monkeypatch.setattr(service, "_write_store", lambda *a: (builds.append(a[0]), write(*a)))
    job_id = await _raw_forecast(user_id)
    keys = ["zarr.json", "tp/zarr.json", "lat/zarr.json", "tp/0/zarr.json"]

    first = await asyncio.gather(
        *(client.get(f"{_store_url(job_id)}/{key}", headers=as_new_user) for key in keys)
    )

    async def no_lookups(_job_id: str) -> list[dict]:
        raise AssertionError("a built map looked up the job's outputs")

    monkeypatch.setattr(job_stores, "list_job_artifacts", no_lookups)
    get_storage().result_file_path(job_id, "output", "fuxi_season_forecast.nc").unlink()
    later = await client.get(f"{_store_url(job_id)}/tp/0/c/0/0/0/0", headers=as_new_user)

    assert [r.status_code for r in first] == [200] * len(keys)
    assert later.status_code == 200
    assert builds == [job_id]


@pytest.mark.asyncio
async def test_a_published_forecast_has_its_map_built_before_it_is_first_opened(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.app import _publish_and_build_maps

    builds: list[str] = []
    write = service._write_store
    monkeypatch.setattr(service, "_write_store", lambda *a: (builds.append(a[0]), write(*a)))
    job_id = insert_job(user_id, {}, job_type="forecast")
    season_file = _unpublished_season_file(job_id, "fuxi")

    await _publish_and_build_maps()
    await map_builds.finish_building()
    built_before_opening = list(builds)
    season_file.unlink()
    root = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)

    assert built_before_opening == [job_id]
    assert root.status_code == 200
    assert builds == [job_id]


def _unpublished_season_file(job_id: str, model: str) -> Path:
    from ai_almanac.server.services.storage import get_storage

    season_file = get_storage().result_file_path(job_id, "output", f"{model}_season_forecast.nc")
    season_file.parent.mkdir(parents=True, exist_ok=True)
    _season().to_netcdf(season_file)
    return season_file


@pytest.mark.asyncio
async def test_one_map_failing_to_build_still_builds_the_others(
    user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services.artifacts import publish_pending

    built: list[str] = []
    write = service._write_store

    def flaky_write(job_id: str, ref: service.StoreRef, build: service.BuildStore) -> None:
        if ref.name == "aifs":
            raise OSError("storage unavailable")
        write(job_id, ref, build)
        built.append(ref.name)

    monkeypatch.setattr(service, "_write_store", flaky_write)
    job_id = insert_job(user_id, {}, job_type="forecast")
    _unpublished_season_file(job_id, "aifs")
    _unpublished_season_file(job_id, "fuxi")
    await publish_pending()

    await map_builds.build_job_stores(job_id)

    assert built == ["fuxi"]


@pytest.mark.asyncio
async def test_deleting_a_job_drops_its_map_build_still_waiting_to_run(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services.artifacts import publish_pending

    builds: list[str] = []
    monkeypatch.setattr(service, "_write_store", lambda *a: builds.append(a[0]))
    job_id = insert_job(user_id, {}, job_type="forecast")
    _unpublished_season_file(job_id, "fuxi")
    await publish_pending()

    async with map_builds._one_build_at_a_time:
        map_builds.start_building(job_id)
        deleted = await client.delete(f"/jobs/{job_id}", headers=as_new_user)
    await map_builds.finish_building()

    assert deleted.status_code == 204
    assert builds == []


@pytest.mark.asyncio
async def test_unknown_maps_are_not_found(
    client, user_id: str, as_new_user: dict[str, str], subtests: pytest.Subtests
) -> None:
    job_id = await _raw_forecast(user_id)
    for path in [
        "raw/aifs/zarr.json",
        "raw/fuxi/missing.json",
        "raw/fuxi/tp/%2E%2E/%2E%2E/x",
        "raw/fuxi/a//b",
        "onset/weekly_model/weekly/zarr.json",
        "onset/hourly_model/weekly/zarr.json",
        "raw/fu%00xi/zarr.json",
        "raw/fuxi/tp%0A/zarr.json",
    ]:
        with subtests.test(path=path):
            resp = await client.get(f"/jobs/{job_id}/maps/v1/{path}", headers=as_new_user)
            assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_an_unreadable_season_file_has_no_map(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _raw_forecast(user_id, write=lambda p: p.write_bytes(b"not netcdf"))

    resp = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_a_season_too_large_to_build_on_the_server_has_no_map(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch
) -> None:
    monkeypatch.setattr(service, "SERVER_BUILD_MAX_VALUES", _season()["tp"].size - 1)
    job_id = await _raw_forecast(user_id)

    resp = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)

    assert resp.status_code == 422
    assert resp.json()["detail"] == "This forecast's map isn't available."


def test_a_season_file_builds_the_same_store_read_one_issue_at_a_time(tmp_path: Path) -> None:
    from ai_almanac_tools.maps.store import season_store_objects

    season_path = tmp_path / "season.nc"
    _season().to_netcdf(season_path, engine="h5netcdf")

    actual = season_store_objects(season_path)
    expected = store_objects(raw_forecast_fields(_season()))

    assert actual.keys() == expected.keys()
    for key, expected_bytes in expected.items():
        actual_bytes = actual[key]
        if "/c/" in key:
            assert gzip.decompress(actual_bytes) == gzip.decompress(expected_bytes), key
            # Only the gzip modification time (header bytes 4 through 7) may differ.
            assert actual_bytes[:4] == expected_bytes[:4], key
            assert actual_bytes[8:] == expected_bytes[8:], key
        else:
            assert actual_bytes == expected_bytes, key


@pytest.mark.asyncio
async def test_a_listed_season_file_that_is_gone_has_no_map(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    from ai_almanac.server.services.storage import get_storage

    job_id = await _raw_forecast(user_id)
    get_storage().result_file_path(job_id, "output", "fuxi_season_forecast.nc").unlink()

    resp = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)

    assert resp.status_code == 422
    assert "missing" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_an_unevenly_spaced_forecast_has_no_map_and_is_not_listed_again(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    uneven = _season(lats=[8.0, 8.25, 9.0])
    job_id = await _raw_forecast(user_id, write=lambda p: uneven.to_netcdf(p))

    first = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)
    again = await client.get(f"{_store_url(job_id)}/zarr.json", headers=as_new_user)
    listing = await client.get(f"/jobs/{job_id}/maps", headers=as_new_user)

    assert (first.status_code, again.status_code) == (404, 404)
    assert "evenly spaced" in first.json()["detail"]
    assert listing.json()["raw"] == []


@pytest.mark.asyncio
async def test_maps_are_only_for_complete_jobs_with_forecasts(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    benchmark = insert_job(user_id, {}, job_type="benchmark")
    running = insert_job(user_id, {}, job_type="forecast", status="running")

    listing = await client.get(f"/jobs/{benchmark}/maps", headers=as_new_user)
    assert listing.json() == {"raw": [], "onset": []}
    assert (await client.get(f"/jobs/{running}/maps", headers=as_new_user)).status_code == 409


@pytest.mark.asyncio
async def test_a_map_store_is_private_to_the_job_owner(
    client, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "auth_mode", "proxy")
    monkeypatch.setattr(settings, "admin_subjects", "boss")
    monkeypatch.setattr(settings, "admin_emails", "")
    job_id = await _raw_forecast(user_id)
    stranger = {"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}

    listing = await client.get(f"/jobs/{job_id}/maps", headers=stranger)
    store = await client.get(f"{_store_url(job_id)}/zarr.json", headers=stranger)

    assert (listing.status_code, store.status_code) == (404, 404)


# Onset maps: blend probability CSVs gridded into stores.

_ONSET_CSV_HEADER = "id,time,lat,lon,onset_threshold,cv_week1,cv_week2,cv_week3,cv_week4,cv_later"


def _onset_csv(points: list[tuple[float, float]]) -> str:
    """Week 1 holds a chance of 0.1 * (issue index + 1) at every point; the rest is later."""
    rows = [
        f"{lat}_{lon},{issue},{lat},{lon},20,{0.1 * (i + 1)},0,0,0,{1 - 0.1 * (i + 1)}"
        for i, issue in enumerate(_ISSUES)
        for lat, lon in points
    ]
    return "\n".join([_ONSET_CSV_HEADER, *rows])


# A 0.5° grid missing its centre and one corner cell, as a country mask leaves it.
_GRID_POINTS = [
    (8.0, 38.0),
    (8.0, 38.5),
    (8.5, 38.0),
    (8.5, 39.0),
    (9.0, 38.0),
    (9.0, 38.5),
    (9.0, 39.0),
]
_DISTRICT_CENTROIDS = [(8.13, 38.71), (9.02, 38.74), (7.05, 38.47), (11.59, 37.39)]


def _parsed(points: list[tuple[float, float]]) -> dict:
    return blend_forecast.parse_blend_forecast(_onset_csv(points), blend_forecast.WEEKLY_COLUMNS)


def test_onset_points_are_placed_on_the_grid_they_sit_on() -> None:
    fields = onset_fields(_parsed(_GRID_POINTS), "weekly")

    (chance,) = fields.fields
    assert fields.lats.tolist() == [8.0, 8.5, 9.0]
    assert fields.lons.tolist() == [38.0, 38.5, 39.0]
    assert chance.steps == (1, 2, 3, 4, 5)
    week1 = chance.data.values[1, 0]
    assert week1[0, 0] == pytest.approx(0.2)
    assert np.isnan(week1[1, 1])  # the masked centre
    assert np.isnan(week1[0, 2])  # the masked corner


def test_scattered_onset_points_are_not_gridded() -> None:
    with pytest.raises(IrregularGrid):
        onset_fields(_parsed(_DISTRICT_CENTROIDS), "weekly")


def test_an_onset_store_keeps_the_onset_threshold(tmp_path: Path) -> None:
    for key, data in store_objects(onset_fields(_parsed(_GRID_POINTS), "weekly")).items():
        (tmp_path / key).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / key).write_bytes(data)

    root = zarr.open_group(tmp_path, mode="r")

    assert root.attrs["onset_threshold"] == 20
    assert root["onset_prob"].attrs["step"] == {
        "unit": "week",
        "values": [1, 2, 3, 4, 5],
        "open_ended": True,
    }
    assert root["onset_prob"].attrs["display"]["smooth"] is False


async def _blend(user_id: str, points: list[tuple[float, float]] = _GRID_POINTS) -> str:
    job_id = insert_job(user_id, {}, job_type="blend")
    text = _onset_csv(points)
    await publish_output(
        job_id, blend_forecast.WEEKLY_PROBABILITIES_CSV, lambda p: p.write_text(text)
    )
    return job_id


def _onset_url(job_id: str) -> str:
    return f"/jobs/{job_id}/maps/v1/onset/weekly_model/weekly"


@pytest.mark.asyncio
async def test_a_blend_lists_its_onset_map(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _blend(user_id)

    resp = await client.get(f"/jobs/{job_id}/maps", headers=as_new_user)

    assert resp.json() == {
        "raw": [],
        "onset": [
            {
                "model": "weekly_model",
                "resolution": "weekly",
                "url": _onset_url(job_id),
                "variables": ["onset_prob"],
            }
        ],
    }


@pytest.mark.asyncio
async def test_an_onset_map_store_is_served_and_cacheable_for_good(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _blend(user_id)

    root = await client.get(f"{_onset_url(job_id)}/zarr.json", headers=as_new_user)
    chunk = await client.get(f"{_onset_url(job_id)}/onset_prob/0/c/1/0/0/0", headers=as_new_user)

    assert root.status_code == 200
    assert root.headers["cache-control"] == "private, max-age=31536000, immutable"
    codes = np.frombuffer(gzip.decompress(chunk.content), dtype="uint8").reshape(5, 3, 3)
    assert codes[0, 0, 0] == Encoding("linear", 0.0, 1.0).encode(np.array([0.2]))[0]
    assert codes[0, 1, 1] == 0


@pytest.mark.asyncio
async def test_district_onset_forecasts_have_no_gridded_map(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = await _blend(user_id, _DISTRICT_CENTROIDS)

    resp = await client.get(f"{_onset_url(job_id)}/zarr.json", headers=as_new_user)
    listing = await client.get(f"/jobs/{job_id}/maps", headers=as_new_user)

    assert resp.status_code == 404
    assert listing.json()["onset"] == []


@pytest.mark.asyncio
async def test_an_unparseable_onset_csv_says_so_in_one_sentence(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = insert_job(user_id, {}, job_type="blend")
    text = f"{_ONSET_CSV_HEADER}\n8.0_38.0,2026-06-01,8.0,38.0,20,not-a-number,0,0,0,1"
    await publish_output(
        job_id, blend_forecast.WEEKLY_PROBABILITIES_CSV, lambda p: p.write_text(text)
    )

    resp = await client.get(f"{_onset_url(job_id)}/zarr.json", headers=as_new_user)

    assert resp.status_code == 422
    assert resp.json()["detail"] == "The forecast's outputs could not be turned into a map"


@pytest.mark.asyncio
async def test_day_level_onset_maps_stay_behind_their_flag(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enable_day_level_blend", False)
    job_id = insert_job(user_id, {}, job_type="blend")
    await publish_output(job_id, "daily_onset_probabilities.csv", lambda p: p.write_text("id,time"))

    listing = await client.get(f"/jobs/{job_id}/maps", headers=as_new_user)
    store = await client.get(
        f"/jobs/{job_id}/maps/v1/onset/daily_model/daily/zarr.json", headers=as_new_user
    )

    assert listing.json()["onset"] == []
    assert store.status_code == 404


@pytest.mark.asyncio
async def test_a_built_day_level_onset_map_is_hidden_again_when_its_flag_is_turned_off(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services.storage import get_storage

    job_id = insert_job(user_id, {}, job_type="blend")
    ref = service.onset_store(blend_forecast.ForecastView("daily_model", "daily"))
    get_storage().write_derived(job_id, ref.derived_name(service.ROOT_MARKER), b"{}")
    url = f"/jobs/{job_id}/maps/v1/onset/daily_model/daily/zarr.json"

    monkeypatch.setattr(settings, "enable_day_level_blend", True)
    shown = await client.get(url, headers=as_new_user)
    monkeypatch.setattr(settings, "enable_day_level_blend", False)
    hidden = await client.get(url, headers=as_new_user)

    assert shown.status_code == 200
    assert hidden.status_code == 404
