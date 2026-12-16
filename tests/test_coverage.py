"""Data sources are scored together where both have data, not by a shared region label."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_almanac.server.services import coverage
from ai_almanac.server.services.registry import CatalogSnapshot

EAST_AFRICA = {"lat_min": -12.0, "lat_max": 18.0, "lon_min": 28.0, "lon_max": 52.0}
ETHIOPIA = {"lat_min": 3.0, "lat_max": 15.0, "lon_min": 33.0, "lon_max": 48.0}
INDIA = {"lat_min": 6.0, "lat_max": 36.0, "lon_min": 68.0, "lon_max": 98.0}


def _source(name: str, region: str | None, bounds: dict | None) -> dict:
    metadata = {"spatial_bounds": bounds} if bounds else {}
    return {"id": name.lower(), "name": name, "region": region, "metadata": metadata}


def _registry_model(name: str, region: str | None, bounds: dict | None) -> dict:
    """A model as the catalog lists it: the row's metadata at the top level."""
    return {
        "id": name.lower(),
        "display_name": name,
        "region": region or "",
        "spatial_bounds": bounds,
    }


def test_an_archive_covering_more_than_one_region_is_scored_with_any_observations_inside_it() -> (
    None
):
    observations = _source("Highland gauges", "ethiopia", ETHIOPIA)
    archive = _source("East Africa hindcasts", None, EAST_AFRICA)

    assert coverage.scored_together(observations, archive)


def test_sources_filed_under_one_region_are_refused_when_their_data_does_not_meet() -> None:
    observations = _source("Highland gauges", "ethiopia", ETHIOPIA)
    misfiled = _source("Monsoon hindcasts", "ethiopia", INDIA)

    assert coverage.mismatch(observations, misfiled) == (
        "Monsoon hindcasts has no data where Highland gauges does."
    )


@pytest.mark.parametrize(
    ("model_region", "paired"), [("ethiopia", True), ("india", False), (None, False)]
)
def test_a_source_of_unknown_extent_is_matched_by_the_region_it_was_filed_under(
    model_region: str | None, paired: bool
) -> None:
    observations = _source("Highland gauges", "ethiopia", ETHIOPIA)
    older = _source("Older hindcasts", model_region, None)

    assert coverage.scored_together(observations, older) is paired


def test_data_reaches_an_area_only_when_every_source_has_data_in_it() -> None:
    gauges = _source("Highland gauges", "ethiopia", ETHIOPIA)
    monsoon = _source("Monsoon hindcasts", "india", INDIA)
    unknown = _source("Older hindcasts", "ethiopia", None)

    assert coverage.reaches(ETHIOPIA, gauges, unknown)
    assert not coverage.reaches(ETHIOPIA, gauges, monsoon)
    assert coverage.reaches({"display_name": "No box of its own"}, monsoon)


def test_only_sources_known_to_have_no_data_in_an_area_are_missing_from_it() -> None:
    gauges = _source("Highland gauges", "ethiopia", ETHIOPIA)
    monsoon = _source("Monsoon hindcasts", "india", INDIA)
    unknown = _source("Older hindcasts", "ethiopia", None)
    on_0_360 = _source("GraphCast", None, _on_0_360(ETHIOPIA))

    missing = coverage.missing_from(ETHIOPIA, [gauges, monsoon, unknown, on_0_360])

    assert [source["name"] for source in missing] == ["Monsoon hindcasts"]


def test_extents_share_the_part_of_an_area_they_all_cover() -> None:
    north = {"lat_min": 9.0, "lat_max": 20.0, "lon_min": 30.0, "lon_max": 50.0}
    south = {"lat_min": -5.0, "lat_max": 6.0, "lon_min": 30.0, "lon_max": 50.0}

    assert coverage.shared_within(ETHIOPIA, [north, None]) == {**ETHIOPIA, "lat_min": 9.0}
    assert coverage.shared_within(ETHIOPIA, [None]) == ETHIOPIA
    assert coverage.shared_within(ETHIOPIA, [north, south]) is None


def test_extents_share_an_area_across_the_antimeridian() -> None:
    pacific = {"lat_min": -10.0, "lat_max": 10.0, "lon_min": 170.0, "lon_max": 190.0}
    just_east = {"lat_min": -10.0, "lat_max": 10.0, "lon_min": -175.0, "lon_max": -160.0}

    assert coverage.shared_within(pacific, [just_east]) == {**pacific, "lon_min": 185.0}


def test_models_are_offered_for_the_chosen_observations_wherever_they_were_filed() -> None:
    catalog = CatalogSnapshot(
        regions=(),
        models=(
            _registry_model("Regional", "ethiopia", ETHIOPIA),
            _registry_model("Global", None, EAST_AFRICA),
            _registry_model("Elsewhere", "india", INDIA),
        ),
        observations=(_source("gauges", "ethiopia", ETHIOPIA),),
    )

    offered = [model["display_name"] for model in catalog.models_for("gauges", "ethiopia")]

    assert offered == ["Regional", "Global"]


def test_before_observations_are_chosen_models_are_offered_by_region() -> None:
    catalog = CatalogSnapshot(
        regions=(),
        models=(
            _registry_model("Regional", "ethiopia", ETHIOPIA),
            _registry_model("Global", None, EAST_AFRICA),
        ),
    )

    offered = [model["display_name"] for model in catalog.models_for(None, "ethiopia")]

    assert offered == ["Regional"]


# --- through a submission ------------------------------------------------------


async def _submit(
    client,
    headers,
    monkeypatch: pytest.MonkeyPatch,
    *,
    observations_region: str | None,
    model_region: str | None,
    params: dict | None = None,
):
    async def no_launch(job_id: str) -> None:
        return None

    monkeypatch.setattr("ai_almanac.server.services.local_runner.launch_job", no_launch)
    root = Path(__file__).parents[1] / "testdata" / "ethiopia"
    obs = await client.post(
        "/data-sources",
        json={
            "kind": "obs",
            "name": "Highland observations",
            "path": str(root / "obs"),
            "region": observations_region,
            "metadata": {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"},
        },
    )
    model = await client.post(
        "/data-sources",
        json={
            "kind": "model",
            "name": "Unfiled forecast",
            "path": str(root / "fuxi"),
            "region": model_region,
            "metadata": {"file_pattern": "{}.nc", "model_var": "tp", "model_type": "AIWP"},
        },
    )
    return await client.post(
        "/jobs",
        headers=headers,
        json={
            "dataset_id": obs.json()["id"],
            "model_name": model.json()["id"],
            "params": params or {},
        },
    )


@pytest.mark.asyncio
async def test_a_forecast_source_filed_under_no_region_is_scored_in_its_observations_region(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await _submit(
        client, as_new_user, monkeypatch, observations_region="ethiopia", model_region=None
    )

    assert response.status_code == 201, response.text
    job = response.json()
    assert (job["region_id"], job["romp_region"]) == ("ethiopia", "Ethiopia")


@pytest.mark.asyncio
async def test_sources_filed_under_no_region_are_scored_where_their_data_overlaps(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await _submit(
        client, as_new_user, monkeypatch, observations_region=None, model_region=None
    )

    assert response.status_code == 201, response.text
    job = response.json()
    assert (job["region_id"], job["romp_region"]) == (None, "custom")
    params = job["params"]
    assert params["lat_min"] < params["lat_max"] and params["lon_min"] < params["lon_max"]


@pytest.mark.asyncio
async def test_a_region_the_data_does_not_reach_is_refused_before_anything_runs(
    client, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await _submit(
        client,
        as_new_user,
        monkeypatch,
        observations_region=None,
        model_region=None,
        params={"region": "india"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "The selected data does not reach India."


async def _unfiled_sources(client) -> tuple[str, str]:
    root = Path(__file__).parents[1] / "testdata" / "ethiopia"
    obs = await client.post(
        "/data-sources",
        json={
            "kind": "obs",
            "name": "Unfiled observations",
            "path": str(root / "obs"),
            "region": None,
            "metadata": {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"},
        },
    )
    model = await client.post(
        "/data-sources",
        json={
            "kind": "model",
            "name": "Unfiled forecast",
            "path": str(root / "fuxi"),
            "region": None,
            "metadata": {"file_pattern": "{}.nc", "model_var": "tp", "model_type": "AIWP"},
        },
    )
    return obs.json()["id"], model.json()["id"]


@pytest.mark.asyncio
async def test_models_are_listed_for_observations_by_where_both_have_data(
    client, as_new_user: dict[str, str]
) -> None:
    obs_id, model_id = await _unfiled_sources(client)

    for_observations = await client.get(
        "/jobs/models", params={"dataset_id": obs_id}, headers=as_new_user
    )
    for_unknown = await client.get(
        "/jobs/models", params={"dataset_id": "no-such-dataset"}, headers=as_new_user
    )

    assert [model["id"] for model in for_observations.json()] == [model_id]
    assert for_unknown.json() == []


@pytest.mark.asyncio
async def test_a_benchmark_is_not_held_up_for_want_of_a_region(
    client, as_new_user: dict[str, str], user_id: str
) -> None:
    from ai_almanac.server.services import benchmark_domain

    obs_id, model_id = await _unfiled_sources(client)

    spec, validation, _ = await benchmark_domain.check_benchmark_spec(
        {"dataset_id": obs_id, "model_ids": [model_id]}, user_id
    )

    assert spec.region_id is None
    assert validation.missing_fields == []
    assert not [error for error in validation.errors if "region" in error.lower()]
    assert not [error for error in validation.errors if "no data where" in error]


AMERICAS_WEST = {"lat_min": -10.0, "lat_max": 30.0, "lon_min": -100.0, "lon_max": -60.0}
WEST_AFRICA = {"lat_min": 4.0, "lat_max": 20.0, "lon_min": -17.0, "lon_max": 51.0}


def _on_0_360(box: dict) -> dict:
    return {**box, "lon_min": box["lon_min"] % 360, "lon_max": box["lon_max"] % 360}


def test_a_model_stored_0_to_360_is_scored_with_observations_stored_minus_180_to_180() -> None:
    observations = _source("CHIRPS", None, AMERICAS_WEST)
    model = _source("GraphCast", None, _on_0_360(AMERICAS_WEST))

    assert coverage.mismatch(observations, model) is None
    assert coverage.overlap(AMERICAS_WEST, _on_0_360(AMERICAS_WEST)) == AMERICAS_WEST


def test_a_global_grid_shares_all_of_an_area_that_crosses_its_seam() -> None:
    whole_globe = {"lat_min": -90.0, "lat_max": 90.0, "lon_min": 0.0, "lon_max": 359.75}

    assert coverage.overlap(WEST_AFRICA, whole_globe) == WEST_AFRICA
    assert coverage.overlap(whole_globe, WEST_AFRICA) == WEST_AFRICA


def test_spans_on_either_side_of_the_antimeridian_share_what_they_cover() -> None:
    pacific = {"lat_min": -10.0, "lat_max": 10.0, "lon_min": 170.0, "lon_max": 190.0}
    just_east = {"lat_min": -10.0, "lat_max": 10.0, "lon_min": -175.0, "lon_max": -160.0}

    assert coverage.overlap(pacific, just_east) == {**pacific, "lon_min": 185.0}
    assert coverage.overlap(pacific, INDIA) is None
