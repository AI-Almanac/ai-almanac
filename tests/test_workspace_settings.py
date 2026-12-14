"""Workspace settings: the season, study area, and season year a workspace works in."""

from __future__ import annotations

import json

from ai_almanac.server.services import workspace_settings
from ai_almanac.server.services.seasons import SeasonWindow
from tests.helpers.workspaces import workspace_with_session

KIREMT = {
    "name": "Kiremt",
    "starts": "05-01",
    "ends": "07-31",
}
AMHARA = {"level": "adm1", "units": ["Amhara"], "iso": "ETH", "geometry": None}
HIGHLANDS = {"lat_min": 8.0, "lat_max": 12.0, "lon_min": 36.0, "lon_max": 40.0}


async def _patch(client, headers, workspace_id: str, body: dict):
    return await client.patch(f"/workspaces/{workspace_id}/settings", headers=headers, json=body)


async def test_workspace_settings_create_patch_clear_and_effective_round_trip(
    client, as_new_user
) -> None:
    initial = {"season": KIREMT, "study_area": AMHARA, "season_year": 2026}
    made = await client.post(
        "/workspaces", headers=as_new_user, json={"name": "Amhara 2026", "settings": initial}
    )
    assert made.status_code == 201, made.text
    stored = await client.get(f"/workspaces/{made.json()['id']}/settings", headers=as_new_user)
    assert stored.json() == {**initial, "reference_onset": None, "blend_search_start": "05-01"}

    workspace, _ = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]
    url = f"/workspaces/{wid}/settings"
    effective_url = f"{url}/effective"
    unset = {
        "season": None,
        "study_area": None,
        "season_year": None,
        "reference_onset": None,
        "blend_search_start": None,
    }

    fresh = await client.get(url, headers=as_new_user)
    effective_unset = await client.get(effective_url, headers=as_new_user)
    assert (fresh.status_code, fresh.json()) == (200, unset)
    assert effective_unset.json() == {
        "season": SeasonWindow().model_dump(),
        "study_area": None,
        "season_year": None,
        "reference_onset": None,
        "blend_search_start": "05-01",
    }

    updated = await _patch(client, as_new_user, wid, {"season": KIREMT})
    detail = await client.get(f"/workspaces/{wid}", headers=as_new_user)
    effective_set = await client.get(effective_url, headers=as_new_user)
    kept = await _patch(client, as_new_user, wid, {})
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "season": KIREMT,
        "study_area": None,
        "season_year": None,
        "reference_onset": None,
        "blend_search_start": "05-01",
    }
    assert detail.json()["settings"] == updated.json()
    assert effective_set.json() == updated.json()
    assert kept.json() == updated.json()

    for area in (AMHARA, HIGHLANDS):
        with_area = await _patch(client, as_new_user, wid, {"study_area": area})
        assert with_area.status_code == 200, with_area.text
        assert with_area.json() == {
            "season": KIREMT,
            "study_area": area,
            "season_year": None,
            "reference_onset": None,
            "blend_search_start": "05-01",
        }

    with_year = await _patch(client, as_new_user, wid, {"season_year": 2026})
    kept_year = await _patch(client, as_new_user, wid, {"season": KIREMT})
    cleared = await _patch(
        client,
        as_new_user,
        wid,
        {"season": None, "study_area": None, "season_year": None, "reference_onset": None},
    )
    assert with_year.json()["season_year"] == 2026
    assert kept_year.json()["season_year"] == 2026
    assert cleared.json() == unset


async def test_invalid_workspace_settings_are_refused_with_422(client, as_new_user) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)
    wid = workspace["id"]

    unknown = await _patch(client, as_new_user, wid, {"colour": "blue"})
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "Invalid workspace settings: unknown setting colour"

    one_day = await _patch(client, as_new_user, wid, {"season": {**KIREMT, "ends": "05-01"}})
    assert one_day.status_code == 422
    assert one_day.json()["detail"].startswith(
        "Invalid workspace settings: season: the season ends on the day it starts, 05-01"
    )
    assert "Value error" not in one_day.json()["detail"]

    missing_iso = await _patch(
        client, as_new_user, wid, {"study_area": {"level": "adm1", "units": ["Amhara"]}}
    )
    assert missing_iso.status_code == 422
    assert "three-letter code" in missing_iso.json()["detail"]

    bad_year = await _patch(client, as_new_user, wid, {"season_year": 1066})
    assert bad_year.status_code == 422
    assert "season_year" in bad_year.json()["detail"]

    unchanged = await client.get(f"/workspaces/{wid}/settings", headers=as_new_user)
    assert unchanged.json() == {
        "season": None,
        "study_area": None,
        "season_year": None,
        "reference_onset": None,
        "blend_search_start": None,
    }

    before = (await client.get("/workspaces", headers=as_new_user)).json()
    refused_create = await client.post(
        "/workspaces",
        headers=as_new_user,
        json={"name": "Amhara", "settings": {"study_area": {"level": "adm1", "units": ["Amhara"]}}},
    )
    assert refused_create.status_code == 422
    assert (await client.get("/workspaces", headers=as_new_user)).json() == before


async def test_another_user_cannot_read_or_change_the_settings(client, as_new_user) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)
    stranger = {"X-Forwarded-User": "pytest-stranger"}

    read = await client.get(f"/workspaces/{workspace['id']}/settings", headers=stranger)
    written = await _patch(client, stranger, workspace["id"], {"season": KIREMT})

    assert (read.status_code, written.status_code) == (404, 404)


def test_settings_written_by_a_newer_release_still_open() -> None:
    raw = '{"season": {"name": "Kiremt"}, "observation_dataset": "chirps"}'

    assert workspace_settings.parse_settings(raw).season == SeasonWindow(name="Kiremt")


async def test_a_season_given_with_onset_names_is_kept_as_its_start_and_end(
    client, as_new_user
) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)
    onset_named = {
        "name": "Kiremt",
        "onset_search_start": "05-01",
        "reference_onset": "06-01",
        "last_issue_date": "07-31",
    }

    updated = await _patch(client, as_new_user, workspace["id"], {"season": onset_named})

    assert updated.status_code == 200, updated.text
    assert updated.json()["season"] == KIREMT


def test_a_saved_season_keeps_its_start_and_end() -> None:
    saved = workspace_settings.serialize(workspace_settings.parse_patch({"season": KIREMT}))

    assert json.loads(saved)["season"] == KIREMT
    assert workspace_settings.parse_settings(saved).season.model_dump() == KIREMT


def test_a_season_saved_with_its_own_reference_onset_keeps_it_for_new_blends() -> None:
    legacy = json.dumps(
        {
            "season": {
                "name": "Kiremt",
                "onset_search_start": "05-01",
                "reference_onset": "06-15",
                "last_issue_date": "07-31",
            }
        }
    )

    settings = workspace_settings.parse_settings(legacy)
    saved = json.loads(workspace_settings.serialize(settings))

    assert settings.reference_onset == "06-15"
    assert saved["reference_onset"] == "06-15"
    assert workspace_settings.parse_settings(json.dumps(saved)).reference_onset == "06-15"


def test_a_stored_season_that_runs_into_the_next_year_still_opens() -> None:
    stored = json.dumps({"season": {"name": "Winter", "starts": "12-01", "ends": "02-28"}})

    settings = workspace_settings.parse_settings(stored)

    assert settings.season.crosses_new_year
    assert json.loads(workspace_settings.serialize(settings))["season"] == {
        "name": "Winter",
        "starts": "12-01",
        "ends": "02-28",
    }


async def test_a_new_workspace_can_start_with_a_season_that_runs_into_the_next_year(
    client, as_new_user
) -> None:
    winter = {"name": "Winter", "starts": "12-01", "ends": "02-28"}

    made = await client.post(
        "/workspaces", headers=as_new_user, json={"name": "Winter", "settings": {"season": winter}}
    )

    assert made.status_code == 201, made.text
    shown = await client.get(f"/workspaces/{made.json()['id']}", headers=as_new_user)
    assert shown.json()["settings"]["season"] == winter


async def test_a_season_that_runs_into_the_next_year_can_be_saved(client, as_new_user) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)
    winter = {"name": "Winter", "starts": "12-01", "ends": "02-28"}

    updated = await _patch(client, as_new_user, workspace["id"], {"season": winter})

    assert updated.status_code == 200, updated.text
    assert updated.json()["season"] == winter
    assert updated.json()["blend_search_start"] is None


async def test_the_settings_say_where_a_new_blend_searches_for_onset(client, as_new_user) -> None:
    workspace, _ = await workspace_with_session(client, as_new_user)

    updated = await _patch(client, as_new_user, workspace["id"], {"season": KIREMT})
    shown = await client.get(f"/workspaces/{workspace['id']}", headers=as_new_user)

    assert updated.json()["blend_search_start"] == "05-01"
    assert shown.json()["settings"]["blend_search_start"] == "05-01"
