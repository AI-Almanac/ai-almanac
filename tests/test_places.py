"""Places are looked up from boundary reference data: countries, and the units inside one."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from ai_almanac.server.services import boundaries
from tests.helpers.places import REGIONS

LISTING = [
    {"boundaryISO": "KEN", "boundaryName": "Kenya", "boundaryType": "ADM0"},
    {"boundaryISO": "eth", "boundaryName": "Ethiopia", "boundaryType": "ADM0"},
    {"boundaryISO": "KEN", "boundaryName": "Kenya", "boundaryType": "ADM0"},
    {"boundaryName": "Nameless code"},
    "not an entry",
]


def test_each_country_is_listed_once_by_name_with_its_code() -> None:
    assert boundaries.countries_from(LISTING) == [
        {"iso": "ETH", "name": "Ethiopia"},
        {"iso": "KEN", "name": "Kenya"},
    ]


def test_a_listing_that_is_not_a_list_names_no_countries() -> None:
    assert boundaries.countries_from({"error": "upstream"}) == []


@pytest.mark.asyncio
async def test_countries_are_asked_of_the_boundary_service_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def listing(session, url: str):
        asked.append(url)
        return LISTING

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_fetch_json", listing)

    first = await client.get("/places/countries")
    second = await client.get("/places/countries")

    assert first.status_code == 200
    assert (
        first.json()
        == second.json()
        == [
            {"iso": "ETH", "name": "Ethiopia"},
            {"iso": "IND", "name": "India"},
            {"iso": "KEN", "name": "Kenya"},
        ]
    )
    assert len(asked) == 1 and asked[0].endswith("/gbOpen/ALL/ADM0/")


@pytest.mark.asyncio
async def test_no_countries_is_reported_as_the_boundary_service_failing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(session, url: str):
        return []

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_fetch_json", nothing)

    assert (await client.get("/places/countries")).status_code == 502


@pytest.mark.asyncio
async def test_outlines_are_read_by_country_code_with_no_region_involved(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str]] = []

    async def kenya(iso: str, level: str) -> dict:
        asked.append((iso, level))
        return {"metadata": {}, "geojson": {"type": "FeatureCollection", "features": []}}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)
    monkeypatch.setattr(boundaries, "_COUNTRIES", [{"iso": "KEN", "name": "Kenya"}])

    response = await client.get("/places/ken/boundaries/adm1")

    assert response.status_code == 200
    assert response.json()["geojson"]["type"] == "FeatureCollection"
    assert asked == [("KEN", "adm1")]


@pytest.mark.asyncio
async def test_outlines_are_encoded_once_and_sent_compressed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str]] = []

    async def kenya(iso: str, level: str) -> dict:
        asked.append((iso, level))
        return {"metadata": {"boundaryName": "Kenya"}, "geojson": REGIONS}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)
    monkeypatch.setattr(boundaries, "_COUNTRIES", [{"iso": "KEN", "name": "Kenya"}])

    first = await client.get("/places/KEN/boundaries/adm1")
    second = await client.get("/places/KEN/boundaries/adm1")

    assert first.headers["content-encoding"] == second.headers["content-encoding"] == "gzip"
    assert (
        first.json() == second.json() == {"metadata": {"boundaryName": "Kenya"}, "geojson": REGIONS}
    )
    assert asked == [("KEN", "adm1")]


@pytest.mark.asyncio
async def test_outlines_asked_for_together_are_loaded_and_encoded_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    async def kenya(iso: str, level: str) -> dict:
        asked.append(iso)
        await asyncio.sleep(0.01)
        return {"metadata": {}, "geojson": REGIONS}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)

    first, second = await asyncio.gather(
        boundaries.load_encoded_boundary("KEN", "adm1"),
        boundaries.load_encoded_boundary("KEN", "adm1"),
    )

    assert first is second
    assert asked == ["KEN"]


@pytest.mark.asyncio
async def test_a_client_that_cannot_decompress_is_sent_plain_outlines(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def kenya(iso: str, level: str) -> dict:
        return {"metadata": {}, "geojson": REGIONS}

    monkeypatch.setattr(boundaries, "load_boundary", kenya)
    monkeypatch.setattr(boundaries, "_COUNTRIES", [{"iso": "KEN", "name": "Kenya"}])

    response = await client.get(
        "/places/KEN/boundaries/adm1", headers={"Accept-Encoding": "identity"}
    )

    assert "content-encoding" not in response.headers
    assert json.loads(response.content) == {"metadata": {}, "geojson": REGIONS}


@pytest.mark.asyncio
async def test_something_that_is_not_a_country_code_has_no_outlines(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(iso: str, level: str) -> dict:
        raise AssertionError("the boundary service should not be asked")

    monkeypatch.setattr(boundaries, "load_boundary", never)

    assert (await client.get("/places/kenya/boundaries/adm1")).status_code == 404


@pytest.mark.asyncio
async def test_a_code_no_country_has_is_refused_without_asking_for_its_outlines(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(iso: str, level: str) -> dict:
        raise AssertionError("the boundary service should not be asked")

    monkeypatch.setattr(boundaries, "_COUNTRIES", [{"iso": "KEN", "name": "Kenya"}])
    monkeypatch.setattr(boundaries, "load_boundary", never)

    response = await client.get("/places/zzz/boundaries/adm1")

    assert response.status_code == 404
    assert "ZZZ" in response.text


@pytest.mark.asyncio
async def test_an_outline_service_that_cannot_be_reached_is_tried_again_then_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import aiohttp

    calls: list[str] = []

    async def unreachable(session, url: str):
        calls.append(url)
        raise aiohttp.ClientConnectionError()

    monkeypatch.setattr(boundaries, "_read_json", unreachable)

    with pytest.raises(boundaries.BoundaryUnavailable, match="www.geoboundaries.org could not"):
        await boundaries._fetch_json(None, "https://www.geoboundaries.org/api/current/x/")
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_a_connection_that_drops_once_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [TimeoutError(), {"ok": True}]

    async def flaky(session, url: str):
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(boundaries, "_read_json", flaky)

    assert await boundaries._fetch_json(None, "https://www.geoboundaries.org/x/") == {"ok": True}


@pytest.mark.asyncio
async def test_a_blend_whose_outlines_cannot_be_fetched_says_so_with_a_502(
    client: httpx.AsyncClient, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services import job_submission

    async def unreachable(area, region_def):
        raise boundaries.BoundaryUnavailable("The boundary service could not be reached")

    monkeypatch.setattr(boundaries, "attach_unit_outlines", unreachable)

    params = {"focus_area": {"level": "adm1", "units": ["Amhara"], "iso": "ETH"}}
    with pytest.raises(job_submission.HTTPException) as refused:
        await job_submission._with_unit_outlines(params, None)
    assert refused.value.status_code == 502
    assert "could not be reached" in refused.value.detail


@pytest.mark.asyncio
async def test_an_unhandled_error_keeps_its_message_from_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_almanac.server.app import app

    async def broken():
        raise RuntimeError("internal detail /srv/secret")

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "list_countries", broken)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as quiet:
        response = await quiet.get("/places/countries")

    assert response.status_code == 500
    assert "/srv/secret" not in response.text


@pytest.mark.asyncio
async def test_a_service_that_cannot_be_reached_is_not_asked_again_for_another_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import aiohttp

    calls: list[str] = []

    async def unreachable(session, url: str):
        calls.append(url)
        raise aiohttp.ClientConnectionError()

    monkeypatch.setattr(boundaries, "_read_json", unreachable)

    with pytest.raises(boundaries.BoundaryUnreachable):
        await boundaries._fetch_metadata(None, "ETH", "ADM1")
    assert len({url.split("/api/current/")[1].split("/")[0] for url in calls}) == 1
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_local_disk_cache_serves_countries_and_outlines_when_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_almanac import paths

    calls: list[str] = []

    async def live_json(session, url: str):
        calls.append(url)
        if url.endswith("/gbOpen/ALL/ADM0/"):
            return LISTING
        if "/ETH/ADM1/" in url:
            return {
                "boundaryID": "ETH-ADM1",
                "boundaryName": "Ethiopia",
                "boundaryType": "ADM1",
                "simplifiedGeometryGeoJSON": "https://example.test/eth-adm1.geojson",
            }
        if url == "https://example.test/eth-adm1.geojson":
            return REGIONS
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_CACHE", {})
    monkeypatch.setattr(boundaries, "_fetch_json", live_json)

    countries = await boundaries.list_countries()
    outline = await boundaries.load_boundary("ETH", "adm1")

    countries_cache = paths.cache_dir() / "boundaries" / "countries.json"
    outline_cache = paths.cache_dir() / "boundaries" / "ETH" / "ADM1.json"
    assert countries_cache.is_file()
    assert outline_cache.is_file()
    assert len(calls) == 3

    async def offline(session, url: str):
        raise boundaries.BoundaryUnreachable("offline")

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_CACHE", {})
    monkeypatch.setattr(boundaries, "_fetch_json", offline)

    assert await boundaries.list_countries() == countries
    assert await boundaries.load_boundary("ETH", "adm1") == outline


@pytest.mark.asyncio
async def test_unwritable_local_cache_does_not_fail_live_boundary_fetches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_almanac.server.services import boundary_copies

    def read_only(target, value) -> None:
        raise PermissionError("read-only filesystem")

    async def live_json(session, url: str):
        return LISTING

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_fetch_json", live_json)
    monkeypatch.setattr(boundary_copies, "_write_local_atomic", read_only)

    listed = await boundaries.list_countries()
    assert any(country["iso"] == "ETH" for country in listed)


@pytest.mark.asyncio
async def test_list_countries_falls_back_to_packaged_regions_when_offline_and_fetches_when_online(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    online = False
    fetch_calls: list[int] = []

    async def no_copy():
        return []

    async def fetch():
        fetch_calls.append(1)
        if not online:
            raise boundaries.BoundaryUnreachable("offline")
        return [{"iso": "KEN", "name": "Kenya"}, {"iso": "UGA", "name": "Uganda"}]

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_read_copied_countries", no_copy)
    monkeypatch.setattr(boundaries, "fetch_countries", fetch)

    fallback = await boundaries.list_countries()
    assert any(country["iso"] == "ETH" for country in fallback)
    assert any(country["iso"] == "IND" for country in fallback)
    assert not any(country["iso"] == "KEN" for country in fallback)
    assert boundaries._COUNTRIES == [], "offline fallback must not be cached in memory"
    assert len(fetch_calls) == 1

    online = True
    full = await boundaries.list_countries()
    assert any(country["iso"] == "KEN" for country in full)
    assert any(country["iso"] == "UGA" for country in full)
    assert any(country["iso"] == "IND" for country in full)
    assert full == boundaries._COUNTRIES
    assert len(fetch_calls) == 2

    # Subsequent call uses the cached full list without refetching.
    assert await boundaries.list_countries() == full
    assert len(fetch_calls) == 2


@pytest.mark.asyncio
async def test_list_countries_propagates_non_network_boundary_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_copy():
        return []

    async def bad_upstream():
        raise boundaries.BoundaryUnavailable("Boundary upstream response was not JSON")

    monkeypatch.setattr(boundaries, "_COUNTRIES", [])
    monkeypatch.setattr(boundaries, "_read_copied_countries", no_copy)
    monkeypatch.setattr(boundaries, "fetch_countries", bad_upstream)

    with pytest.raises(boundaries.BoundaryUnavailable):
        await boundaries.list_countries()
