"""A run that names its own place is scored there, whatever region its data was filed under."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from ai_almanac.server import tables
from ai_almanac.server.db import get_db
from ai_almanac.server.services import boundaries
from ai_almanac.server.services.focus_area import (
    FocusBox,
    FocusUnits,
    area_bounds,
    parse_focus_area,
)
from ai_almanac.server.services.scoring_region import PlaceNotScorable, scored_by_place

DATA = {"lat_min": 3.0, "lat_max": 15.0, "lon_min": 33.0, "lon_max": 48.0}
INDIA_DATA = {"lat_min": 6.0, "lat_max": 36.0, "lon_min": 68.0, "lon_max": 98.0}


def _square(name: str, lat_min: float, lat_max: float, lon_min: float, lon_max: float) -> dict:
    ring = [
        [lon_min, lat_min],
        [lon_max, lat_min],
        [lon_max, lat_max],
        [lon_min, lat_max],
        [lon_min, lat_min],
    ]
    return {
        "type": "Feature",
        "properties": {"shapeName": name},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def _outlined(place: FocusUnits, *squares: dict) -> FocusUnits:
    return place.model_copy(
        update={"geometry": {"type": "FeatureCollection", "features": list(squares)}}
    )


def _settings(place: FocusUnits) -> dict:
    return {"wet_spell": 3, "focus_area": place.model_dump(mode="json")}


# --- the place itself ----------------------------------------------------------


def test_a_place_names_its_country_by_three_letter_code() -> None:
    place = parse_focus_area({"level": "adm1", "units": ["Turkana"], "iso": " ken "})

    assert isinstance(place, FocusUnits)
    assert place.iso == "KEN"
    with pytest.raises(ValidationError, match="three-letter code"):
        parse_focus_area({"level": "adm1", "units": ["Turkana"], "iso": "Kenya"})


def test_a_whole_country_can_be_picked() -> None:
    country = parse_focus_area({"level": "adm0", "units": ["Kenya"], "iso": "KEN"})

    assert isinstance(country, FocusUnits)
    assert country.level == "adm0"


def test_an_area_is_enclosed_by_the_box_around_all_its_outlines() -> None:
    two_units = _outlined(
        FocusUnits(level="adm1", units=["West", "East"], iso="KEN"),
        _square("West", 1, 3, 34, 36),
        _square("East", 2, 5, 38, 41),
    )
    box = FocusBox(lat_min=8, lat_max=12, lon_min=38, lon_max=40)

    assert area_bounds(two_units) == {"lat_min": 1, "lat_max": 5, "lon_min": 34, "lon_max": 41}
    assert area_bounds(box) == {"lat_min": 8, "lat_max": 12, "lon_min": 38, "lon_max": 40}


@pytest.mark.asyncio
async def test_a_place_with_its_own_country_needs_no_region_for_its_outlines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, str]] = []

    async def kenya(iso: str, level: str) -> dict:
        asked.append((iso, level))
        features = [_square("Turkana", 2, 5, 34, 36), _square("Marsabit", 2, 4, 36, 39)]
        return {"geojson": {"type": "FeatureCollection", "features": features}}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)

    outlined = await boundaries.attach_unit_outlines(
        FocusUnits(level="adm1", units=["Turkana"], iso="KEN"), None
    )

    assert asked == [("KEN", "adm1")]
    assert [f["properties"]["name"] for f in outlined.geometry["features"]] == ["Turkana"]


@pytest.mark.asyncio
async def test_a_country_is_outlined_whole_whatever_name_it_was_picked_by(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def kenya(iso: str, level: str) -> dict:
        country = _square("Republic of Kenya", -5, 5, 34, 42)
        return {"geojson": {"type": "FeatureCollection", "features": [country]}}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)

    outlined = await boundaries.attach_unit_outlines(
        FocusUnits(level="adm0", units=["Kenya"], iso="KEN"), None
    )

    assert area_bounds(outlined) == {"lat_min": -5, "lat_max": 5, "lon_min": 34, "lon_max": 42}


# --- what ROMP is given --------------------------------------------------------


def test_units_in_a_country_romp_knows_keep_its_region_and_are_masked_to_their_outlines() -> None:
    awi = _outlined(
        FocusUnits(level="adm2", units=["Awi"], iso="ETH"), _square("Awi", 10, 11, 36, 37)
    )

    scored = scored_by_place(_settings(awi), awi, DATA, DATA)

    assert scored["region"] == "Ethiopia"
    assert scored["focus_area"]["units"] == ["Awi"]
    assert "lat_min" not in scored


def test_a_whole_country_romp_knows_is_scored_exactly_as_its_region_always_was() -> None:
    india = _outlined(
        FocusUnits(level="adm0", units=["India"], iso="IND"), _square("India", 6, 36, 68, 98)
    )

    scored = scored_by_place(_settings(india), india, INDIA_DATA, INDIA_DATA)

    assert scored == {"wet_spell": 3, "region": "India"}


def test_a_country_romp_knows_is_refused_when_the_data_does_not_reach_it() -> None:
    india = _outlined(
        FocusUnits(level="adm0", units=["India"], iso="IND"), _square("India", 6, 36, 68, 98)
    )

    with pytest.raises(PlaceNotScorable, match="does not overlap"):
        scored_by_place(_settings(india), india, DATA, INDIA_DATA)


def test_a_place_anywhere_else_is_scored_on_its_own_box_within_the_data() -> None:
    turkana = _outlined(
        FocusUnits(level="adm1", units=["Turkana"], iso="KEN"), _square("Turkana", 1, 5, 30, 36)
    )

    scored = scored_by_place(_settings(turkana), turkana, DATA, DATA)

    assert scored["region"] == "custom"
    assert {edge: scored[edge] for edge in DATA} == {
        "lat_min": 3.0,
        "lat_max": 5.0,
        "lon_min": 33.0,
        "lon_max": 36.0,
    }
    assert scored["focus_area"]["units"] == ["Turkana"]
    assert (scored["land_only"], scored["shp_only"]) == (False, False)


def test_a_place_cannot_be_scored_against_data_of_unknown_extent() -> None:
    turkana = _outlined(
        FocusUnits(level="adm1", units=["Turkana"], iso="KEN"), _square("Turkana", 3, 5, 34, 36)
    )

    with pytest.raises(PlaceNotScorable, match="spatial bounds of both data sources"):
        scored_by_place(_settings(turkana), turkana, DATA, None)


# --- through a submission ------------------------------------------------------


async def _ethiopia_sources(client) -> tuple[str, str]:
    root = Path(__file__).parents[1] / "testdata" / "ethiopia"
    obs = await client.post(
        "/data-sources",
        json={
            "kind": "obs",
            "name": "Highland observations",
            "path": str(root / "obs"),
            "region": "ethiopia",
            "metadata": {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"},
        },
    )
    model = await client.post(
        "/data-sources",
        json={
            "kind": "model",
            "name": "Highland forecast",
            "path": str(root / "fuxi"),
            "region": "ethiopia",
            "metadata": {"file_pattern": "{}.nc", "model_var": "tp", "model_type": "AIWP"},
        },
    )
    return obs.json()["id"], model.json()["id"]


async def _job_config(job_id: str) -> dict:
    async with get_db() as conn:
        raw = (
            await conn.execute(
                sa.select(tables.jobs.c.config_json).where(tables.jobs.c.id == job_id)
            )
        ).scalar_one()
    return json.loads(raw)


async def _submit(client, headers, monkeypatch: pytest.MonkeyPatch, place: dict, unit: dict):
    async def boundary(iso: str, level: str) -> dict:
        return {"geojson": {"type": "FeatureCollection", "features": [unit]}}

    async def no_launch(job_id: str) -> None:
        return None

    monkeypatch.setattr(boundaries, "load_boundary", boundary)
    monkeypatch.setattr("ai_almanac.server.services.local_runner.launch_job", no_launch)
    obs_id, model_id = await _ethiopia_sources(client)
    return await client.post(
        "/jobs",
        headers=headers,
        json={"dataset_id": obs_id, "model_name": model_id, "params": {"focus_area": place}},
    )


@pytest.mark.asyncio
async def test_coverage_reports_missing_boundaries_separately_from_grid_failures(monkeypatch):
    import numpy as np
    from fastapi import HTTPException

    from ai_almanac.server.services import benchmark_coverage

    monkeypatch.setattr(
        benchmark_coverage,
        "_source_grid",
        lambda source, **kwargs: (np.array([9.0]), np.array([38.0])),
    )
    place = FocusUnits(level="adm2", units=["A"])
    for area in [place, _outlined(place, _square("A", 8, 10, 37, 39), _square("A", 9, 11, 37, 39))]:
        with pytest.raises(HTTPException) as error:
            await benchmark_coverage.check_coverage(area, [{}])
        assert error.value.status_code == 422
        assert "outline" in error.value.detail


@pytest.mark.asyncio
async def test_coverage_bounds_the_request_and_requires_visible_ready_sources(
    client, as_new_user, monkeypatch
):
    from ai_almanac.server.services import data_sources

    obs_id, model_id = await _ethiopia_sources(client)
    plan = {"dataset_id": obs_id, "model_ids": [model_id], "focus_area": DATA}
    oversized = await client.post(
        "/jobs/coverage",
        headers=as_new_user,
        json={**plan, "model_ids": [f"model-{i}" for i in range(33)]},
    )
    assert oversized.status_code == 422
    assert (
        oversized.json()["detail"]
        == "Choose at most 32 models for an area check, including the reference model."
    )

    original = data_sources.get_source
    override = {"owner_id": "another-user", "visibility": "private"}

    async def get_source(source_id):
        source = await original(source_id)
        return {**source, **override} if source_id == model_id else source

    monkeypatch.setattr(data_sources, "get_source", get_source)
    private = await client.post("/jobs/coverage", headers=as_new_user, json=plan)
    assert private.status_code == 404
    override = {"status": "invalid"}
    pending = await client.post("/jobs/coverage", headers=as_new_user, json=plan)
    assert pending.status_code == 409


def test_cloud_grid_previews_reuse_only_the_current_registration(monkeypatch):
    from unittest.mock import Mock

    import xarray as xr

    from ai_almanac.server.services import benchmark_coverage, object_store
    from ai_almanac.server.services.data_paths import CloudPath

    source = {
        "id": "test-grid",
        "name": "Rain",
        "owner_id": "user",
        "kind": "obs",
        "updated_at": "v1",
        "path": "s3://rain-grid/observations",
    }
    area = FocusBox(lat_min=8, lat_max=10, lon_min=37, lon_max=39)
    listing = Mock(return_value=[CloudPath.parse("s3://rain-grid/observations/2000.nc")])
    monkeypatch.setattr(object_store, "list_files", listing)
    sample = Mock(side_effect=lambda _: xr.Dataset(coords={"lat": [9.0], "lon": [38.0]}))
    monkeypatch.setattr(object_store, "open_nc_metadata", sample)
    clock = Mock(return_value=120)
    monkeypatch.setattr(benchmark_coverage, "time", Mock(monotonic=clock))
    for _ in range(3):
        assert benchmark_coverage.common_cells(area, [source], preview=True).cells == 1
    assert listing.call_count == sample.call_count == 1
    source["updated_at"] = "v2"
    benchmark_coverage.common_cells(area, [source], preview=True)
    clock.return_value += 60
    benchmark_coverage.common_cells(area, [source], preview=True)
    assert listing.call_count == sample.call_count == 3
    benchmark_coverage.common_cells(area, [source])
    assert listing.call_count == sample.call_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status"), [(TimeoutError, 503), (ValueError, 422), (FileNotFoundError, 422)]
)
async def test_grid_checks_keep_source_errors_private_and_distinguish_outages(
    monkeypatch, failure, status
):
    from fastapi import HTTPException

    from ai_almanac.server.services import benchmark_coverage

    def unavailable(*args, **kwargs):
        raise failure("private path")

    monkeypatch.setattr(benchmark_coverage, "_source_grid", unavailable)
    with pytest.raises(HTTPException) as error:
        await benchmark_coverage.check_coverage(FocusBox(**DATA), [{}])
    assert error.value.status_code == status
    assert "private path" not in error.value.detail
    if status == 503:
        assert "try again" in error.value.detail.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("model_lon", [[-2.0000004, -1.0000004], [-2.0, -1.0000004]])
async def test_coverage_rejects_inexact_alignment_even_with_one_shared_cell(
    monkeypatch, model_lon
) -> None:
    import numpy as np
    from fastapi import HTTPException

    from ai_almanac.server.services import benchmark_coverage

    area = _outlined(
        FocusUnits(level="adm2", units=["A"]),
        _square("A", 0.9, 1.1, -2.1, -0.9),
    )
    grids = iter([[-2.0, -1.0], model_lon])
    monkeypatch.setattr(
        benchmark_coverage,
        "_source_grid",
        lambda _, **kwargs: (np.array([1.0]), np.array(next(grids))),
    )
    with pytest.raises(HTTPException) as error:
        await benchmark_coverage.check_coverage(area, [{}, {}])
    assert error.value.status_code == 422
    assert "observation grid" in error.value.detail


def test_a_shifted_model_grid_is_checked_per_place(monkeypatch) -> None:
    import numpy as np

    from ai_almanac.server.services import benchmark_coverage

    area = _outlined(
        FocusUnits(level="adm2", units=["A", "B"]),
        _square("A", 0.9, 1.1, -2.1, -1.9),
        _square("B", 0.9, 1.1, -1.1, -0.9),
    )
    grids = iter(
        [
            (np.array([2.0, 1.0]), np.array([-2.0, -1.0])),
            (np.array([1.0, 2.0]), np.array([-2.0, -0.75])),
        ]
    )
    monkeypatch.setattr(benchmark_coverage, "_source_grid", lambda _, **kwargs: next(grids))
    checked = benchmark_coverage.common_cells(area, [{}, {}])
    assert checked.by_area == {"A": 1, "B": 0}


@pytest.mark.asyncio
async def test_each_zone_needs_a_shared_grid_centre_before_submission(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    west = _square("West Shewa", 8.10, 8.11, 38.10, 38.11)
    south = _square("South West Shewa", 8.10, 8.70, 38.10, 38.70)

    async def boundary(iso: str, level: str) -> dict:
        return {"geojson": {"type": "FeatureCollection", "features": [south, west]}}

    monkeypatch.setattr(boundaries, "load_boundary", boundary)
    obs_id, model_id = await _ethiopia_sources(client)
    area = {
        "level": "adm2",
        "units": ["West Shewa", "South West Shewa"],
        "iso": "ETH",
        "geometry": {"features": [south]},
    }
    plan = {"dataset_id": obs_id, "model_ids": [model_id], "focus_area": area}
    wrong_kind = await client.post(
        "/jobs/coverage", headers=as_new_user, json={**plan, "model_ids": [obs_id]}
    )
    assert wrong_kind.status_code == 404
    checked = await client.post("/jobs/coverage", headers=as_new_user, json=plan)
    assert checked.status_code == 200, checked.text
    assert checked.json() == {"cells": 4, "by_area": {"West Shewa": 0, "South West Shewa": 4}}
    posted = await client.post(
        "/jobs",
        headers=as_new_user,
        json={"dataset_id": obs_id, "model_name": model_id, "params": {"focus_area": area}},
    )
    assert posted.status_code == 422
    assert "inside West Shewa" in posted.json()["detail"]
    area["units"] = ["South West Shewa"]
    result = await client.post("/jobs/coverage", headers=as_new_user, json=plan)
    assert result.json() == {"cells": 4, "by_area": {"South West Shewa": 4}}


@pytest.mark.asyncio
async def test_a_run_in_a_place_romp_does_not_know_is_recorded_under_the_place(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    place = {"level": "adm1", "units": ["Borderland"], "iso": "KEN"}

    response = await _submit(
        client, as_new_user, monkeypatch, place, _square("Borderland", 8, 9, 38, 39)
    )

    assert response.status_code == 201, response.text
    job = response.json()
    assert (job["region_id"], job["region_name"], job["romp_region"]) == (
        None,
        "Borderland",
        "custom",
    )
    params = (await _job_config(job["id"]))["romp_params"]
    assert params["region"] == "custom"
    assert 8 <= params["lat_min"] < params["lat_max"] <= 9
    assert 38 <= params["lon_min"] < params["lon_max"] <= 39
    assert params["focus_area"]["iso"] == "KEN"


@pytest.mark.asyncio
async def test_a_run_in_a_place_the_data_does_not_reach_is_refused(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    place = {"level": "adm1", "units": ["Dakar"], "iso": "SEN"}

    response = await _submit(
        client, as_new_user, monkeypatch, place, _square("Dakar", 14, 15, -18, -17)
    )

    assert response.status_code == 400
    assert "Dakar does not overlap" in response.json()["detail"]
