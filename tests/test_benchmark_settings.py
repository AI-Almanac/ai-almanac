"""Benchmark settings reach ROMP only in shapes ROMP's config file can hold safely.

ROMP exec()s its config as Python source, so a setting that smuggles quotes,
parentheses, or newlines into that source would run as code on the runner.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from ai_almanac.server.services.job_submission import (
    RompParams,
    parse_benchmark_settings,
    skip_missing_years,
)
from ai_almanac.server.services.ledger import Attribution

FIXTURES = Path(__file__).parents[1] / "testdata" / "ethiopia"
CODE = "__import__('os').system('touch /tmp/pwned')"


async def _register(client: httpx.AsyncClient, kind: str, metadata: dict) -> str:
    response = await client.post(
        "/data-sources",
        json={
            "kind": kind,
            "name": f"Ethiopia {kind}",
            "path": str(FIXTURES / ("obs" if kind == "obs" else "fuxi")),
            "region": "ethiopia",
            "metadata": metadata,
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "ready"
    return response.json()["id"]


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    job_ids: list[str] = []

    async def fake_launch(job_id: str) -> None:
        job_ids.append(job_id)

    monkeypatch.setattr("ai_almanac.server.services.local_runner.launch_job", fake_launch)
    return job_ids


async def _register_sources(
    client: httpx.AsyncClient, model_metadata: dict | None = None
) -> tuple[str, str]:
    obs_id = await _register(client, "obs", {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"})
    model_id = await _register(
        client, "model", {"file_pattern": "{}.nc", "model_var": "tp", **(model_metadata or {})}
    )
    return obs_id, model_id


async def _post_job(
    client: httpx.AsyncClient, as_new_user: dict[str, str], sources: tuple[str, str], **job: object
) -> httpx.Response:
    obs_id, model_id = sources
    return await client.post(
        "/jobs",
        headers=as_new_user,
        json={"dataset_id": obs_id, "model_name": model_id, **job},
    )


async def _submit(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    params: dict,
    model_metadata: dict | None = None,
) -> httpx.Response:
    sources = await _register_sources(client, model_metadata)
    return await _post_job(client, as_new_user, sources, params=params)


async def _stored_settings(job_id: str) -> dict:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        row = (
            await conn.execute(text("SELECT config_json FROM jobs WHERE id = :id"), {"id": job_id})
        ).scalar_one()
    return json.loads(row)["romp_params"]


@pytest.mark.asyncio
async def test_settings_that_could_escape_romps_config_are_rejected(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
    subtests: pytest.Subtests,
) -> None:
    sources = await _register_sources(client)
    for field, value in [
        ("init_days", f"0) or {CODE} or (1"),
        ("members", f"0), {CODE}, (1"),
        ("start_date", f"2019-05-01) or {CODE} or ("),
        ("obs_var", f'RAINFALL"\n{CODE}\nx = "'),
        ("model_var", f'tp"; {CODE}; "'),
        ("obs", f"CHIRPS\n{CODE}"),
        ("ref_model", f'climatology" + str({CODE}) + "'),
        ("event_type", "monsoon onset"),
        ("file_pattern", f'{{}}.nc",)\n{CODE}\n#'),
        ("obs_file_pattern", "../../etc/{}.nc"),
        ("nc_mask", f'gs://bucket/mask.nc"\n{CODE}\n#'),
        ("thresh_file", "/data/thresh.nc'"),
        ("ref_model_dir", "gs://bucket/../other"),
    ]:
        with subtests.test(field=field):
            params = {"region": "ethiopia", field: value}
            response = await _post_job(client, as_new_user, sources, params=params)
            assert response.status_code == 422, response.text
            assert field in json.dumps(response.json()["detail"])
            assert launched == []


@pytest.mark.asyncio
async def test_unsafe_model_source_metadata_is_rejected_at_submission(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    response = await _submit(
        client,
        as_new_user,
        {"region": "ethiopia"},
        model_metadata={"members": f"0), {CODE}, (1", "probabilistic": True},
    )

    assert response.status_code == 422
    assert "members" in response.json()["detail"]
    assert launched == []


@pytest.mark.asyncio
async def test_valid_settings_are_stored_in_canonical_form(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    response = await _submit(
        client,
        as_new_user,
        {
            "region": "ethiopia",
            "event_type": "monsoon_onset",
            "init_days": " 0, 3 ",
            "members": "0, 1,2",
            "start_date": "1998-05-02",
            "end_date": "2000-07-29",
            "obs_file_pattern": "{}.nc",
            "nc_mask": "gs://almanac-data-ai-almanac/masks/ethiopia mask.nc",
            "wet_threshold": 25,
        },
    )

    assert response.status_code == 201
    assert launched == [response.json()["id"]]
    settings = await _stored_settings(response.json()["id"])
    assert settings["init_days"] == "0,3"
    assert settings["members"] == "0,1,2"
    assert settings["start_date"] == "1998-05-02"
    assert settings["nc_mask"] == "gs://almanac-data-ai-almanac/masks/ethiopia mask.nc"
    assert settings["region"] == "Ethiopia"


@pytest.mark.parametrize(
    "stored",
    [
        {"init_days": "2,5", "members": "All", "start_date": "1998-05-02"},
        {"init_days": "0", "members": None, "end_date": "2024-07-31"},
        {"members": 51, "date_filter_year": 2020, "file_pattern": "fuxi_{}_*.nc"},
        {"region": "custom", "lat_min": 3.0, "lat_max": 15.0, "lon_min": 33.0, "lon_max": 48.0},
        {"focus_area": {"lat_min": 8.0, "lat_max": 12.0, "lon_min": 38.0, "lon_max": 40.0}},
    ],
)
def test_settings_already_stored_on_jobs_still_parse(stored: dict) -> None:
    """Rerunning a job re-parses its stored settings, so their shapes must round-trip."""
    canonical = RompParams.model_validate(stored).model_dump(mode="json", exclude_none=True)

    assert RompParams.model_validate(canonical).model_dump(mode="json") == (
        RompParams.model_validate(stored).model_dump(mode="json")
    )


@pytest.mark.asyncio
async def test_chat_rerun_reports_invalid_override_without_creating_a_job(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    user_id: str,
    launched: list[str],
) -> None:
    from ai_almanac.server.services import chat_tools
    from ai_almanac.server.services.benchmark_state import BenchmarkScope

    job_id = (await _submit(client, as_new_user, {"region": "ethiopia"})).json()["id"]

    result = await chat_tools.rerun_job(
        chat_tools.RerunJobRequest(
            job_id=job_id, params_override={"obs_var": f'RAINFALL"\n{CODE}'}
        ),
        user_id,
        BenchmarkScope(kind="benchmark_setup", key="setup", title="Setup"),
        Attribution.by_user(user_id),
    )

    assert "obs_var" in result["error"]
    assert launched == [job_id]


def test_years_skipped_for_missing_data_survive_into_the_stored_settings() -> None:
    resolved = skip_missing_years(
        {"start_date": "2011-05-01", "end_date": "2015-07-31"},
        obs_missing=set(),
        model_missing={2013},
    )

    stored = parse_benchmark_settings(resolved)

    assert stored["years"] == [2011, 2012, 2014, 2015]
    assert stored["years_clim"] == [2011, 2012, 2013, 2014, 2015]


@pytest.mark.parametrize(
    "job",
    [
        {"params": {"nc_mask": "/etc/passwd"}},
        {"params": {"thresh_file": "data/thresholds.nc"}},
        {"params": {"ref_model_dir": "/app"}},
    ],
)
@pytest.mark.asyncio
async def test_shared_deployments_reject_host_paths_in_jobs(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
    monkeypatch: pytest.MonkeyPatch,
    job: dict,
) -> None:
    sources = await _register_sources(client)
    monkeypatch.setattr("ai_almanac.settings.settings.deployment_mode", "shared")

    response = await _post_job(
        client,
        as_new_user,
        sources,
        **{**job, "params": {"region": "ethiopia", **job.get("params", {})}},
    )

    assert response.status_code == 422
    assert "must be gs:// URLs" in response.json()["detail"]
    assert launched == []


@pytest.mark.asyncio
async def test_shared_deployments_accept_cloud_paths_in_jobs(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = await _register_sources(client)
    monkeypatch.setattr("ai_almanac.settings.settings.deployment_mode", "shared")

    response = await _post_job(
        client,
        as_new_user,
        sources,
        params={"region": "ethiopia", "nc_mask": "gs://almanac-data-ai-almanac/masks/eth.nc"},
    )

    assert response.status_code == 201
    assert launched == [response.json()["id"]]


@pytest.mark.asyncio
async def test_jobs_read_their_registered_observations_whatever_obs_dir_is_sent(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    response = await _post_job(
        client,
        as_new_user,
        await _register_sources(client),
        obs_dir="gs://almanac-uploads-ai-almanac/another-users-job/",
        params={"region": "ethiopia"},
    )

    assert response.status_code == 201
    assert response.json()["obs_dir"] == str((FIXTURES / "obs").resolve())


@pytest.mark.asyncio
async def test_a_benchmark_carries_its_models_file_pattern_to_the_scoring_engine(
    client: httpx.AsyncClient, as_new_user: dict[str, str], launched: list[str], tmp_path: Path
) -> None:
    import shutil

    renamed = tmp_path / "renamed"
    renamed.mkdir()
    for year_file in (FIXTURES / "fuxi").glob("*.nc"):
        shutil.copy(year_file, renamed / f"my_model_{year_file.name}")
    obs_id = await _register(client, "obs", {"obs_file_pattern": "{}.nc", "obs_var": "RAINFALL"})
    model = await client.post(
        "/data-sources",
        json={
            "kind": "model",
            "name": "Renamed model",
            "path": str(renamed),
            "region": "ethiopia",
            "metadata": {"file_pattern": "my_model_{}.nc", "model_var": "tp"},
        },
    )
    assert model.json()["status"] == "ready"

    response = await _post_job(client, as_new_user, (obs_id, model.json()["id"]))

    assert response.status_code in (200, 201), response.text
    assert (await _stored_settings(response.json()["id"]))["file_pattern"] == "my_model_{}.nc"


@pytest.mark.asyncio
async def test_romp_params_boundary_validation_returns_422(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
    subtests: pytest.Subtests,
) -> None:
    sources = await _register_sources(client)
    cases = [
        ({"onset_percentage_threshold": 0.0}, "onset_percentage_threshold"),
        ({"onset_percentage_threshold": 1.2}, "onset_percentage_threshold"),
        ({"mok": "02-30"}, "mok"),
        ({"mok": "13-01"}, "mok"),
        ({"fallback_date": "02-29"}, "fallback_date"),
        ({"members": 1}, "members"),
        ({"members": "1"}, "members"),
        ({"members": "0,0"}, "duplicates"),
        ({"wet_spell": 3, "dry_spell": 7, "dry_extent": 5}, "dry_extent"),
        ({"verification_window_list": [[15, 10]]}, "verification_window"),
        ({"verification_window_list": [[1, 15], [1, 15]]}, "duplicate"),
        ({"verification_window_list": [[1, 35]], "max_forecast_day": 30}, "verification_window"),
        (
            {"verification_window_list": [[1, 15], [16, 30]], "tolerance_days_list": [3]},
            "tolerance_days_list",
        ),
        (
            {"verification_window_list": [[1, 15]], "tolerance_days_list": [-1]},
            "tolerance_days_list",
        ),
        ({"day_bins": [[1, 10], [8, 15]]}, "non-overlapping"),
        ({"day_bins": [[16, 20], [1, 5]]}, "non-overlapping"),
        (
            {
                "verification_window_list": [[1, 15], [16, 30]],
                "day_bins": [[1, 5], [6, 10], [11, 15]],
            },
            "contains no day_bins",
        ),
        (
            {
                "max_forecast_day": 28,
                "verification_window_list": [[1, 14], [15, 28]],
            },
            "does not lie inside any verification window",
        ),
        (
            {
                "max_forecast_day": 20,
                "verification_window_list": [[1, 10], [11, 20]],
                "day_bins": [[1, 5], [6, 12], [13, 20]],
            },
            "does not lie inside any verification window",
        ),
        (
            {
                "probabilistic": True,
                "verification_window_list": [[1, 15]],
                "tolerance_days_list": [3],
                "day_bins": [[1, 5], [16, 20]],
            },
            "last verification window",
        ),
    ]
    for bad_params, expected_fragment in cases:
        with subtests.test(params=bad_params):
            params = {"region": "ethiopia", **bad_params}
            response = await _post_job(client, as_new_user, sources, params=params)
            assert response.status_code == 422, response.text
            assert expected_fragment in json.dumps(response.json()["detail"])
            assert launched == []


@pytest.mark.asyncio
async def test_ref_model_source_id_populates_job_config_and_enforces_visibility(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    obs_id, model_id = await _register_sources(client)
    ref_resp = await client.post(
        "/data-sources",
        json={
            "kind": "model",
            "name": "ECMWF Baseline",
            "path": str(FIXTURES / "fuxi"),
            "region": "ethiopia",
            "metadata": {"file_pattern": "{}.nc", "model_var": "tp", "unit_cvt": 1000.0},
        },
    )
    assert ref_resp.status_code == 201
    ref_id = ref_resp.json()["id"]

    # Valid shared reference model populates ref_model / ref_model_dir / ref_model_config
    ok = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "ref_model_source_id": ref_id},
    )
    assert ok.status_code == 201, ok.text
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        raw_cfg = (
            await conn.execute(
                text("SELECT config_json FROM jobs WHERE id = :id"), {"id": ok.json()["id"]}
            )
        ).scalar_one()
    cfg = json.loads(raw_cfg)
    assert cfg["ref_model"] == "ECMWF_Baseline"
    assert cfg["ref_model_dir"] == str((FIXTURES / "fuxi").resolve())
    assert cfg["ref_model_config"]["model_var"] == "tp"
    assert cfg["ref_model_config"]["file_pattern"] == "{}.nc"
    assert cfg["ref_model_config"]["unit_cvt"] == 1000.0

    # Passing an obs source id as ref_model_source_id is rejected (400)
    bad_kind = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "ref_model_source_id": obs_id},
    )
    assert bad_kind.status_code == 400

    # Private reference model owned by another user is hidden (404)
    private_ref_resp = await client.post(
        "/data-sources",
        headers={"X-Forwarded-User": "other-owner"},
        json={
            "kind": "model",
            "name": "Private Ref",
            "path": str(FIXTURES / "fuxi"),
            "region": "ethiopia",
            "metadata": {"file_pattern": "{}.nc", "model_var": "tp"},
        },
    )
    assert private_ref_resp.status_code == 201
    private_ref_id = private_ref_resp.json()["id"]
    # Mark private explicitly in DB (personal mode admin registers shared by default)
    async with get_db() as conn:
        await conn.execute(
            text(
                "UPDATE data_sources SET visibility = 'private', owner_id = 'other-owner' "
                "WHERE id = :id"
            ),
            {"id": private_ref_id},
        )

    hidden = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "ref_model_source_id": private_ref_id},
    )
    assert hidden.status_code == 404


@pytest.mark.asyncio
async def test_operational_weekly_28_day_schedule_submits_cleanly(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    response = await _submit(
        client,
        as_new_user,
        {
            "region": "ethiopia",
            "max_forecast_day": 28,
            "verification_window_list": [[1, 14], [15, 28]],
            "tolerance_days_list": [3, 5],
            "day_bins": [[1, 7], [8, 14], [15, 21], [22, 28]],
        },
    )

    assert response.status_code == 201, response.text
    assert launched == [response.json()["id"]]


@pytest.mark.asyncio
async def test_ref_model_source_validates_probabilistic_fit_and_spatial_overlap(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    launched: list[str],
) -> None:
    from ai_almanac.server.db import get_db

    obs_id, model_id = await _register_sources(client)

    async def _register_ref(name: str, metadata: dict) -> str:
        resp = await client.post(
            "/data-sources",
            json={
                "kind": "model",
                "name": name,
                "path": str(FIXTURES / "fuxi"),
                "region": "ethiopia",
                "metadata": {"file_pattern": "{}.nc", "model_var": "tp", **metadata},
            },
        )
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    # Deterministic ref_model rejected for probabilistic job (422)
    det_ref_id = await _register_ref("Deterministic Ref", {"probabilistic": False})
    det_resp = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "probabilistic": True, "ref_model_source_id": det_ref_id},
    )
    assert det_resp.status_code == 422, det_resp.text
    assert "probabilistic" in det_resp.json()["detail"].lower()

    # Probabilistic ref_model accepted for probabilistic job (201)
    prob_ref_id = await _register_ref("Ensemble Ref", {"probabilistic": True})
    prob_resp = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "probabilistic": True, "ref_model_source_id": prob_ref_id},
    )
    assert prob_resp.status_code == 201, prob_resp.text

    async def _patch_meta(source_id: str, patch: dict) -> None:
        async with get_db() as conn:
            raw_meta = (
                await conn.execute(
                    text("SELECT metadata FROM data_sources WHERE id = :id"), {"id": source_id}
                )
            ).scalar_one()
            updated = {**json.loads(raw_meta or "{}"), **patch}
            await conn.execute(
                text("UPDATE data_sources SET metadata = :meta WHERE id = :id"),
                {"meta": json.dumps(updated), "id": source_id},
            )

    # Short forecast_steps on ref_model rejected (422)
    short_ref_id = await _register_ref("Short Ref", {})
    await _patch_meta(short_ref_id, {"forecast_steps": 20})
    short_resp = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "max_forecast_day": 30, "ref_model_source_id": short_ref_id},
    )
    assert short_resp.status_code == 422, short_resp.text
    assert "Short Ref" in short_resp.json()["detail"]

    # Spatially disjoint ref_model vs observations rejected (422)
    disjoint_ref_id = await _register_ref("Disjoint Ref", {})
    await _patch_meta(
        disjoint_ref_id,
        {
            "spatial_bounds": {
                "lat_min": -40.0,
                "lat_max": -20.0,
                "lon_min": -70.0,
                "lon_max": -50.0,
            }
        },
    )
    disjoint_resp = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={"region": "ethiopia", "ref_model_source_id": disjoint_ref_id},
    )
    assert disjoint_resp.status_code == 422, disjoint_resp.text

    # Ref_model overlapping obs overall but disjoint from focus_area rejected (422)
    narrow_ref_id = await _register_ref("Narrow Ref", {})
    await _patch_meta(
        narrow_ref_id,
        {"spatial_bounds": {"lat_min": 3.0, "lat_max": 6.0, "lon_min": 33.0, "lon_max": 36.0}},
    )
    focus_resp = await _post_job(
        client,
        as_new_user,
        (obs_id, model_id),
        params={
            "region": "ethiopia",
            "focus_area": {"lat_min": 10.0, "lat_max": 14.0, "lon_min": 40.0, "lon_max": 44.0},
            "ref_model_source_id": narrow_ref_id,
        },
    )
    assert focus_resp.status_code == 422, focus_resp.text
    assert "Narrow Ref" in focus_resp.json()["detail"]
