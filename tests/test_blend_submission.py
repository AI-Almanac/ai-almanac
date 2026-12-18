"""create_blend_for_user — blend job assembly and dispatch.

Seeds gs:// obs/model data sources directly (bypassing path validation), stubs
the job runner so no Modal call happens, and asserts the persisted job carries
the blend discriminator and routing config the ModalRunner relies on.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import text

from ai_almanac.server.services import job_submission
from ai_almanac.server.services.execution import RunnerHandle
from ai_almanac.server.services.focus_area import FocusBox, FocusUnits
from ai_almanac.server.services.job_submission import (
    BlendCreate,
    BlendParams,
    create_blend_for_user,
)
from ai_almanac.server.services.ledger import Attribution
from ai_almanac.server.tables import jobs
from tests.helpers.forecasts import FakeRunner, forecast_a_linked_blend
from tests.helpers.records import link_forecast_model, seed_source


@pytest_asyncio.fixture
async def _stub_runner(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(job_submission, "get_job_runner", FakeRunner)


@pytest.mark.asyncio
@pytest.mark.parametrize("day_level", [False, True])
async def test_create_blend_persists_blend_routing_config(
    client, user_id: str, _stub_runner, monkeypatch: pytest.MonkeyPatch, day_level: bool
) -> None:
    from ai_almanac.server.db import get_db
    from ai_almanac.settings import settings

    monkeypatch.setattr(settings, "enable_day_level_blend", day_level)
    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    gencast_id = await seed_source("model", "GenCast", "gs://data/models/gencast")
    aifs_id = await seed_source("model", "AIFS", "gs://data/models/aifs")

    out = await create_blend_for_user(
        BlendCreate(
            name="my blend",
            obs_dataset_id=obs_id,
            model_ids=[gencast_id, aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    assert out.name == "my blend"
    assert out.model_names == ["gencast", "aifs"]

    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().fetchone()
    assert row["job_type"] == "blend"
    assert row["runner"] == "modal"
    config = json.loads(row["config_json"])
    assert config["modal_function"] == "run_blend_with_calendar"
    assert config["modal_score_function"] == "score_live_forecast_with_calendar"
    assert config["model_names"] == ["gencast", "aifs"]
    # training 2019:2024 ∪ cv 2024 → the staging years, resolved server-side.
    assert config["forecast_years"] == [2019, 2020, 2021, 2022, 2023, 2024]
    assert config["model_files"]["gencast"] == [
        f"gs://data/models/gencast/{year}.nc" for year in range(2019, 2025)
    ]
    assert config["model_files"]["aifs"] == [
        f"gs://data/models/aifs/{year}.nc" for year in range(2019, 2025)
    ]
    assert config["blend_params"]["training_years"] == "2019:2024"
    params = config["blend_params"]
    assert params["cutoff_month_day"] == "05-01"
    assert params["issue_end_month_day"] == "07-31"
    assert params["fixed_cutoff_month_day"] == params["ref_onset_month_day"] == "06-01"
    assert config["train_day_level_blend"] is day_level


@pytest.mark.asyncio
async def test_blend_config_carries_each_models_registered_dims_and_units(
    client, user_id: str, _stub_runner
) -> None:
    from ai_almanac.server.db import get_db

    dims = {"init_time": "time", "step": "prediction_timedelta_daily", "lat": "lat", "lon": "lon"}
    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd")
    aifs_id = await seed_source(
        "model",
        "AIFS v2",
        "gs://data/models/aifs",
        extra_metadata={"forecast_dims": dims, "unit_cvt": 1000.0},
    )
    legacy_id = await seed_source("model", "FuXi", "gs://data/models/fuxi")

    out = await create_blend_for_user(
        BlendCreate(
            name="india",
            obs_dataset_id=obs_id,
            model_ids=[aifs_id, legacy_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().fetchone()
    layouts = json.loads(row["config_json"])["model_layouts"]
    assert layouts["aifs_v2"] == {"forecast_dims": dims, "unit_cvt": 1000.0}
    assert layouts["fuxi"] == {"forecast_dims": None, "unit_cvt": 1.0}


@pytest.mark.asyncio
async def test_post_blends_rejects_a_start_date_dim_blending_cannot_decode(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd", years=(2000, 2024))
    model_id = await seed_source(
        "model",
        "Renamed",
        "gs://data/models/renamed",
        years=(2000, 2024),
        extra_metadata={"forecast_dims": {"init_time": "issued", "step": "lead"}},
    )

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "renamed",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {"training_years": "2010:2020", "cv_holdout_years": "2020"},
        },
    )

    assert response.status_code == 400
    assert "Renamed names it 'issued'" in response.json()["detail"]


@pytest.mark.asyncio
async def test_post_blends_rejects_thin_climatology_coverage(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    """The API must apply the same coverage rule as the UI and the chat path:
    the onset climatology needs MIN_ONSET_YEARS of observations before the
    first forecast year."""
    obs_id = await seed_source("obs", "ERA5 thin", "gs://data/obs/thin", years=(2010, 2024))
    model_id = await seed_source("model", "AIFS", "gs://data/models/aifs", years=(2010, 2024))

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "too early",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            # Obs start 2010 → the first estimable forecast year is 2020.
            "params": {"training_years": "2015:2024", "cv_holdout_years": "2024"},
        },
    )

    assert response.status_code == 400
    assert "Climatology needs 10 years of observations" in response.json()["detail"]


@pytest.mark.parametrize(
    ("obs_step", "models", "expected"),
    [
        (
            0.25,
            [("GraphCast", 2.0), ("AIFS", 0.25), ("FuXi", 1.0), ("Legacy", None)],
            [
                "The observations are on a 0.25° grid, but FuXi is on a 1° grid; "
                "GraphCast is on a 2° grid. Choose observations and models on the same grid."
            ],
        ),
        (None, [("GraphCast", 2.0)], []),
        (0.25, [("AIFS", 0.25)], []),
    ],
)
def test_grid_mismatch_names_each_model_off_the_observation_grid(
    obs_step: float | None, models: list, expected: list[str]
) -> None:
    assert job_submission.grid_mismatch_errors(obs_step, models) == expected


@pytest.mark.asyncio
async def test_post_blends_rejects_models_on_another_grid(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    obs_id = await seed_source(
        "obs", "IMD 0.25", "gs://data/obs/imd", years=(1990, 2024), grid_step=0.25
    )
    model_id = await seed_source(
        "model", "GraphCast", "gs://data/models/gc", years=(1990, 2024), grid_step=2.0
    )

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "mismatched",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {"training_years": "2010:2020", "cv_holdout_years": "2020"},
        },
    )

    assert response.status_code == 400
    assert "GraphCast is on a 2° grid" in response.json()["detail"]


@pytest.mark.asyncio
async def test_post_jobs_rejects_a_model_on_another_grid(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    obs_id = await seed_source("obs", "IMD 0.25", "gs://data/obs/imd", grid_step=0.25)
    model_id = await seed_source("model", "GraphCast", "gs://data/models/gc", grid_step=2.0)

    response = await client.post(
        "/jobs",
        headers=as_new_user,
        json={"dataset_id": obs_id, "model_name": model_id, "params": {"region": "india"}},
    )

    assert response.status_code == 400
    assert "GraphCast is on a 2° grid" in response.json()["detail"]


@pytest.mark.asyncio
async def test_post_blends_accepts_sufficient_coverage(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    obs_id = await seed_source("obs", "ERA5 deep", "gs://data/obs/deep", years=(2010, 2024))
    model_id = await seed_source("model", "AIFS", "gs://data/models/aifs", years=(2010, 2024))

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "late enough",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {"training_years": "2020:2024", "cv_holdout_years": "2024"},
        },
    )

    assert response.status_code == 201, response.text
    # 2020 is exactly `earliest_forecast`, and the boundary is inclusive — a
    # coverage violation would be a 400, so the 201 is what proves the rule.
    # The five-year training span this fixture is forced into (obs starts 2010,
    # so nothing before 2020 is available) does draw the small-sample guardrail,
    # which also confirms the guardrails run on the REST path and not only in
    # the chat validation path.
    warnings = response.json()["warnings"]
    assert any("small sample" in w for w in warnings), warnings
    assert not any("Climatology needs" in w for w in warnings), warnings


@pytest.mark.asyncio
async def test_post_blends_rejects_splits_outside_explicit_forecast_years(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    """The blend trains only on years with staged forecast data, so training/
    holdout years outside an explicit forecast_years spec must be rejected —
    even when the sources carry no year metadata (coverage unenforceable).
    Otherwise the run reaches the final fit with zero training rows and dies
    on an opaque numpy error."""
    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    model_id = await seed_source("model", "AIFS", "gs://data/models/aifs")

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "disjoint split",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {
                "training_years": "1998:2015",
                "cv_holdout_years": "2023",
                "forecast_years": "2020:2024",
            },
        },
    )

    assert response.status_code == 400
    assert "Training years 1998-2015 have no forecast data" in response.json()["detail"]


@pytest.mark.asyncio
async def test_create_blend_warns_when_a_member_cannot_forecast_live(
    client, user_id: str, _stub_runner
) -> None:
    from ai_almanac.server.db import get_db

    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    ngcm_id = await seed_source("model", "NeuralGCM", "gs://data/models/ngcm")
    aifs_id = await seed_source("model", "AIFS", "gs://data/models/aifs")

    out = await create_blend_for_user(
        BlendCreate(
            name="history only",
            obs_dataset_id=obs_id,
            model_ids=[ngcm_id, aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    # Asserted by content rather than by count: the same list also carries any
    # statistical guardrail warnings the config draws (here, a six-year training
    # span), and this test is about the live-forecast note specifically.
    live_forecast = next(w for w in out.warnings if "NeuralGCM" in w)
    assert "cannot be run as a live forecast" in live_forecast

    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().fetchone()
    assert json.loads(row["config_json"])["warnings"] == out.warnings


@pytest.mark.asyncio
async def test_create_forecast_rejects_blend_with_an_unforecastable_member(
    client, user_id: str, _stub_runner
) -> None:
    """Live scoring needs every member's season, so requesting only the runnable
    subset of a history-only blend must fail at submission, not after rollout."""
    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    ngcm_id = await seed_source("model", "NeuralGCM", "gs://data/models/ngcm")
    aifs_id = await seed_source(
        "model", "FuXi", "gs://data/models/fuxi", extra_metadata={"forecast_model_id": "fuxi"}
    )

    blend = await create_blend_for_user(
        BlendCreate(
            name="ngcm + aifs",
            obs_dataset_id=obs_id,
            model_ids=[ngcm_id, aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == blend.id).values(status="complete"))

    with pytest.raises(HTTPException) as exc:
        await job_submission.create_forecast_for_user(
            job_submission.ForecastCreate(blend_id=blend.id, forecast_model_ids=["fuxi"]),
            user_id,
            attribution=Attribution.by_user(user_id),
        )
    assert exc.value.status_code == 400
    assert "neuralgcm: This data isn't linked to a live forecast model." in exc.value.detail
    assert "fuxi:" not in exc.value.detail


@pytest.mark.parametrize(
    ("path", "on_modal", "readable"),
    [
        ("gs://data/models/aifs", True, True),
        ("/data/models/aifs", False, True),
        ("gs://data/models/aifs", False, True),
        ("s3://open-data/models/aifs", False, True),
        # Until the Modal blending app that fetches s3:// has been out a release.
        ("s3://open-data/models/aifs", True, False),
    ],
)
def test_blends_refuse_sources_they_cannot_read_where_they_run(
    path: str, on_modal: bool, readable: bool
) -> None:
    error = job_submission.blend_input_error({"name": "AIFS", "path": path}, on_modal=on_modal)

    assert (error is None) == readable
    assert readable or "'AIFS' can be benchmarked but not blended" in error


_INDIA = {"lat_min": 6.5, "lat_max": 38.5, "lon_min": 66.5, "lon_max": 100.0}
_ETHIOPIA = {"lat_min": 3.0, "lat_max": 15.0, "lon_min": 33.0, "lon_max": 48.0}
_WHOLE_GLOBE = {"lat_min": -90.0, "lat_max": 90.0, "lon_min": 0.0, "lon_max": 359.75}


def _picked_units_in(box: dict) -> FocusUnits:
    """A picked unit whose outline, as attached at submission, is the box."""
    west, east, south, north = box["lon_min"], box["lon_max"], box["lat_min"], box["lat_max"]
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    outline = {"type": "Polygon", "coordinates": [ring]}
    return FocusUnits(
        level="adm1",
        units=["Picked"],
        geometry={"type": "FeatureCollection", "features": [{"geometry": outline}]},
    )


@pytest.mark.parametrize(
    ("area", "extents", "expected"),
    [
        (None, {"IMD": _INDIA}, None),
        (FocusBox(**_ETHIOPIA), {"IMD": _INDIA, "AIFS": _WHOLE_GLOBE}, "IMD has no data in"),
        (FocusBox(**_ETHIOPIA), {"IMD": _INDIA, "Local": _INDIA}, "IMD, Local have no data in"),
        (FocusBox(**_ETHIOPIA), {"CHIRPS": _ETHIOPIA, "AIFS": _WHOLE_GLOBE}, None),
        (FocusBox(**_ETHIOPIA), {"IMD": _INDIA, "Unchecked": None}, "IMD has no data in"),
        (FocusBox(**_ETHIOPIA), {"Unchecked": None}, None),
        (_picked_units_in(_ETHIOPIA), {"IMD": _INDIA, "AIFS": _WHOLE_GLOBE}, "IMD has no data in"),
        (_picked_units_in(_INDIA), {"IMD": _INDIA, "AIFS": _WHOLE_GLOBE}, None),
        (
            FocusBox(lat_min=10.0, lat_max=20.0, lon_min=60.0, lon_max=80.0),
            {
                "North": {"lat_min": 15.0, "lat_max": 25.0, "lon_min": 55.0, "lon_max": 68.0},
                "South": {"lat_min": 5.0, "lat_max": 12.0, "lon_min": 70.0, "lon_max": 90.0},
            },
            "share no data in",
        ),
    ],
)
def test_area_data_error_names_sources_with_no_data_in_the_area(
    area, extents: dict, expected: str | None
) -> None:
    sources = [
        {"name": name, "metadata": {"spatial_bounds": extent} if extent else {}}
        for name, extent in extents.items()
    ]

    error = job_submission.area_data_error(area, sources)

    if expected is None:
        assert error is None
    else:
        assert expected in error


@pytest.mark.asyncio
async def test_post_blends_refuses_an_area_the_observations_do_not_cover(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    from ai_almanac.server.db import get_db

    obs_id = await seed_source(
        "obs", "IMD", "gs://data/obs/imd", (1990, 2024), extra_metadata={"spatial_bounds": _INDIA}
    )
    model_id = await seed_source(
        "model",
        "AIFS",
        "gs://data/models/aifs",
        (1990, 2024),
        extra_metadata={"spatial_bounds": _WHOLE_GLOBE},
    )

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "elsewhere",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {
                "training_years": "2010:2020",
                "cv_holdout_years": "2020",
                "focus_area": _ETHIOPIA,
            },
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"].startswith("IMD has no data in 3°N–15°N, 33°E–48°E.")
    async with get_db() as conn:
        assert (await conn.execute(sa.select(sa.func.count()).select_from(jobs))).scalar_one() == 0


@pytest.mark.asyncio
async def test_post_blends_names_an_s3_source_it_cannot_blend(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner
) -> None:
    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd", years=(1990, 2024))
    model_id = await seed_source(
        "model", "Open model", "s3://open-data/models/m", years=(1990, 2024)
    )

    response = await client.post(
        "/blends",
        headers=as_new_user,
        json={
            "name": "s3 blend",
            "obs_dataset_id": obs_id,
            "model_ids": [model_id],
            "params": {"training_years": "2010:2020", "cv_holdout_years": "2020"},
        },
    )

    assert response.status_code == 422
    assert "'Open model' can be benchmarked but not blended" in response.json()["detail"]


@pytest.mark.asyncio
async def test_blend_config_names_files_by_each_sources_registered_pattern(
    client, user_id: str, _stub_runner
) -> None:
    from ai_almanac.server.db import get_db

    obs_id = await seed_source(
        "obs", "CHIRPS", "gs://data/obs/chirps", extra_metadata={"obs_file_pattern": "chirps_{}.nc"}
    )
    model_id = await seed_source(
        "model",
        "AIFS",
        "gs://data/models/aifs",
        extra_metadata={"file_pattern": "daily/aifs_{}.nc"},
    )

    out = await create_blend_for_user(
        BlendCreate(
            name="patterned",
            obs_dataset_id=obs_id,
            model_ids=[model_id],
            params=BlendParams(training_years="2019:2020", cv_holdout_years="2020"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().fetchone()
    config = json.loads(row["config_json"])
    assert config["model_files"]["aifs"] == [
        "gs://data/models/aifs/daily/aifs_2019.nc",
        "gs://data/models/aifs/daily/aifs_2020.nc",
    ]
    assert config["obs_file_pattern"] == "chirps_{}.nc"


@pytest.mark.asyncio
@pytest.mark.parametrize("pattern", ["aifs_*.nc", "aifs.nc", "aifs_{}_{}.nc"])
async def test_a_model_without_one_named_file_per_year_cannot_be_blended(
    client, user_id: str, _stub_runner, pattern: str
) -> None:
    from fastapi import HTTPException

    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd")
    model_id = await seed_source(
        "model", "AIFS", "gs://data/models/aifs", extra_metadata={"file_pattern": pattern}
    )

    with pytest.raises(HTTPException) as exc:
        await create_blend_for_user(
            BlendCreate(
                name="unpatterned",
                obs_dataset_id=obs_id,
                model_ids=[model_id],
                params=BlendParams(training_years="2019:2020", cv_holdout_years="2020"),
            ),
            user_id,
            attribution=Attribution.by_user(user_id),
        )
    assert exc.value.status_code == 422
    assert "'AIFS' needs a file pattern with a single '{}'" in exc.value.detail


@pytest.mark.asyncio
async def test_create_blend_rejects_non_model_source(client, user_id: str, _stub_runner) -> None:
    from fastapi import HTTPException

    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")

    with pytest.raises(HTTPException) as exc:
        await create_blend_for_user(
            BlendCreate(
                name="bad",
                obs_dataset_id=obs_id,
                model_ids=[obs_id],  # an obs source is not a valid model
                params=BlendParams(training_years="2024", cv_holdout_years="2024"),
            ),
            user_id,
            attribution=Attribution.by_user(user_id),
        )
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"start_year": 1990, "end_year": 2020}, (1990, 2020)),
        ({"start_year": "1990", "end_year": "2020"}, (1990, 2020)),
        ({"start_year": "unknown", "end_year": 2020}, (None, 2020)),
        ({"start_year": {"a": 1}, "end_year": 2020}, (None, 2020)),
        ({"start_year": True, "end_year": 2020}, (None, 2020)),
        ({}, (None, None)),
    ],
)
def test_source_year_range_parses_registered_years(
    metadata: dict, expected: tuple[int | None, int | None]
) -> None:
    """Source metadata is a free-form caller-supplied dict, so a year that isn't
    one must read as unregistered rather than reaching the coverage arithmetic
    and 500ing."""
    assert job_submission.source_year_range({"metadata": metadata}) == expected


@pytest.mark.asyncio
async def test_create_blend_hides_another_users_private_obs_source(
    client, user_id: str, _stub_runner
) -> None:
    """An obs source id is not a capability: the coverage error would otherwise
    disclose a private source's registered years to anyone holding its id."""
    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    obs_id = await seed_source("obs", "Someone else's ERA5", "gs://data/obs/india", (1990, 2024))
    gencast_id = await seed_source("model", "GenCast", "gs://data/models/gencast", (2000, 2024))
    async with get_db() as conn:
        await conn.execute(
            text(
                "UPDATE data_sources SET owner_id = 'another-user', visibility = 'private' "
                "WHERE id = :id"
            ),
            {"id": obs_id},
        )

    with pytest.raises(HTTPException) as exc:
        await create_blend_for_user(
            BlendCreate(
                name="peek",
                obs_dataset_id=obs_id,
                model_ids=[gencast_id],
                params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
            ),
            user_id,
            attribution=Attribution.by_user(user_id),
        )
    assert exc.value.status_code == 404
    assert "1990" not in str(exc.value.detail)


@pytest.mark.parametrize("spec", ["0:99999999", "1:2024", "2019:99999", "-5:5"])
def test_parse_year_spec_rejects_years_outside_the_calendar(spec: str) -> None:
    """A range spec expands into a list before anything else validates it, so an
    absurd bound must fail parsing rather than allocate."""
    with pytest.raises(ValueError, match="year out of range"):
        job_submission._parse_year_spec(spec)


@pytest.mark.asyncio
async def test_not_ready_shared_source_does_not_disclose_its_path(
    client, user_id: str, _stub_runner
) -> None:
    """A registration failure names the source's gs:// path, so only its owner
    sees the real reason -- a shared source just reports not-ready."""
    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    obs_id = await seed_source("obs", "Shared ERA5", "gs://private-bucket/obs/india")
    async with get_db() as conn:
        await conn.execute(
            text(
                "UPDATE data_sources SET owner_id = 'another-user', visibility = 'shared', "
                "status = 'invalid', validation_error = :err WHERE id = :id"
            ),
            {
                "id": obs_id,
                "err": "No files match '*.nc' under gs://private-bucket/obs/india.",
            },
        )

    with pytest.raises(HTTPException) as exc:
        await job_submission._resolve_obs_dir(obs_id, user_id)

    assert exc.value.status_code == 409
    assert "private-bucket" not in str(exc.value.detail)
    assert exc.value.detail == "Observation source is not ready"


def test_blend_coverage_rejects_forecast_years_a_source_is_missing():
    coverage = job_submission.blend_year_coverage(
        (1990, 2012),
        [(2000, 2012)],
        job_submission.source_missing_years({"missing_years": [2005, "2007", "x"]}),
    )

    errors = job_submission.blend_coverage_errors([2004, 2005, 2006, 2007], coverage)

    assert any("no data for 2005, 2007" in error for error in errors)
    assert job_submission.blend_coverage_errors([2004, 2006], coverage) == []


# --- BlendParams onset definition -------------------------------------------


def test_blend_params_accepts_legacy_mok_month_day_alias() -> None:
    # onset_blending renamed "MOK date" to "reference onset"; pre-rename clients
    # and stored payloads still say mok_month_day.
    params = job_submission.BlendParams(
        training_years="2019:2024", cv_holdout_years="2024", mok_month_day="06-05"
    )
    assert params.ref_onset_month_day == "06-05"
    dumped = params.model_dump(exclude_none=True)
    assert "mok_month_day" not in dumped
    assert dumped["ref_onset_month_day"] == "06-05"

    # The new name wins when both are present.
    params = job_submission.BlendParams(
        training_years="2019:2024",
        cv_holdout_years="2024",
        mok_month_day="06-05",
        ref_onset_month_day="06-10",
    )
    assert params.ref_onset_month_day == "06-10"


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"threshold_mm": 0}, "must be positive"),
        ({"threshold_mm": -3.5}, "must be positive"),
        ({"cutoff_month_day": "2024-05-01"}, "MM-DD"),
        ({"cutoff_month_day": "13-01"}, "MM-DD"),
        ({"ref_onset_month_day": "02-30"}, "MM-DD"),
        ({"cutoff_month_day": "5-1"}, "MM-DD"),
        ({"cutoff_month_day": "02-29"}, "not Feb 29"),
        ({"threshold_mm": float("inf")}, "must be positive"),
        ({"cutoff_month_day": "06-15", "ref_onset_month_day": "06-01"}, "before the first issue"),
        # One override is checked against the other field's default (05-01 / 06-01).
        ({"ref_onset_month_day": "04-15"}, "before the first issue date 05-01"),
        ({"cutoff_month_day": "12-01", "issue_end_month_day": "02-28"}, "one calendar year"),
        ({"issue_end_month_day": "02-30"}, "MM-DD"),
        ({"cutoff_month_day": "08-01", "issue_end_month_day": "08-01"}, "later than"),
    ],
)
def test_blend_params_rejects_bad_onset_definition(overrides: dict, fragment: str) -> None:
    with pytest.raises(ValueError, match=fragment):
        job_submission.BlendParams(training_years="2019:2024", cv_holdout_years="2024", **overrides)


@pytest.mark.parametrize(
    "case", json.loads((Path(__file__).parents[1] / "testdata/blend-calendar.json").read_text())
)
def test_blend_submission_matches_form_calendar(case: dict) -> None:
    fields = case["input"]
    body = {
        "training_years": "2019:2023",
        "cv_holdout_years": "2024",
        "threshold_mm": fields.get("threshold"),
        "cutoff_month_day": fields.get("first"),
        "issue_end_month_day": fields.get("last"),
        "ref_onset_month_day": fields.get("onset"),
    }
    if case["expected"] is None:
        with pytest.raises(ValidationError):
            BlendParams.model_validate(body)
        return

    params = BlendParams.model_validate(body)
    resolved = job_submission.blend_dates(
        params.cutoff_month_day, params.issue_end_month_day, params.ref_onset_month_day
    )
    assert {
        "first": resolved["cutoff_month_day"],
        "last": resolved["issue_end_month_day"],
        "onset": resolved["ref_onset_month_day"],
    } == case["expected"]


def test_late_blend_dates_are_frozen_in_the_forecast_snapshot() -> None:
    params = job_submission.blend_dates("08-01", "10-31", None)
    assert params["ref_onset_month_day"] == params["fixed_cutoff_month_day"] == "08-01"
    assert job_submission.onset_param_errors(None, "08-01", "11-02", "10-31") == []
    snapshot = {"blend_params": params}
    window = job_submission._blend_window(snapshot, None)
    assert (window.starts, window.ends) == ("08-01", "10-31")
    shorter = window.model_copy(update={"ends": "10-15"})
    job_submission._score_through(snapshot, shorter)
    assert snapshot["blend_params"] == {**params, "issue_end_month_day": "10-15"}
    assert params["issue_end_month_day"] == "10-31"


def test_forecast_season_can_only_narrow_new_blends_without_moving_onset() -> None:
    from fastapi import HTTPException

    params = job_submission.blend_dates("08-01", "10-31", "08-10")
    snapshot = {"blend_params": params}
    requested = job_submission.SeasonWindow(name="Fall", starts="09-01", ends="11-30")
    window = job_submission._blend_window(snapshot, requested)
    assert (window.name, window.starts, window.ends) == ("Fall", "09-01", "10-31")
    job_submission._score_through(snapshot, window)
    assert snapshot["blend_params"] == params
    assert params["cutoff_month_day"] == "08-01"
    assert params["ref_onset_month_day"] == params["fixed_cutoff_month_day"] == "08-10"
    for start in ("10-31", "11-01"):
        with pytest.raises(HTTPException) as exc:
            job_submission._blend_window(snapshot, requested.model_copy(update={"starts": start}))
        assert exc.value.status_code == 409
        assert "overlapping" in exc.value.detail


@pytest.mark.asyncio
async def test_linking_member_data_after_training_makes_the_blend_forecastable(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner, monkeypatch
) -> None:
    """Archive names say nothing about the live model; the link on each member's
    data source decides, so a blend trained before linking forecasts once linked."""
    from datetime import date

    from ai_almanac.server.db import get_db
    from ai_almanac.server.services.forecast_pipeline import SeasonPlan

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 6, 15))

    obs_id = await seed_source("obs", "IMD India", "gs://data/obs/india", grid_step=0.25)
    aifs_id = await seed_source("model", "FuXi India 0.25", "gs://data/models/fuxi", grid_step=0.25)
    graphcast_id = await seed_source(
        "model", "GraphCast India 0.25", "gs://data/models/graphcast", grid_step=0.25
    )
    blend = await create_blend_for_user(
        BlendCreate(
            name="india",
            obs_dataset_id=obs_id,
            model_ids=[aifs_id, graphcast_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == blend.id).values(status="complete"))
    assert blend.forecast_models == {}

    await link_forecast_model(aifs_id, "fuxi")
    await link_forecast_model(graphcast_id, "graphcast_operational")

    listed = (await client.get("/blends", headers=as_new_user)).json()
    linked = {"fuxi_india_0_25": "fuxi", "graphcast_india_0_25": "graphcast_operational"}
    assert next(b for b in listed if b["id"] == blend.id)["forecast_models"] == linked
    detail = await client.get(f"/blends/{blend.id}", headers=as_new_user)
    assert detail.status_code == 200
    assert detail.json() == next(b for b in listed if b["id"] == blend.id)
    from ai_almanac.server.services import job_access

    with monkeypatch.context() as patch:
        patch.setattr(job_access, "can_read", lambda *_: False)
        hidden = await client.get(f"/blends/{blend.id}", headers=as_new_user)
        assert hidden.status_code == 404

    forecast = await job_submission.create_forecast_for_user(
        job_submission.ForecastCreate(blend_id=blend.id),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        row = (
            (await conn.execute(sa.select(jobs).where(jobs.c.id == forecast.id)))
            .mappings()
            .fetchone()
        )
    plan = SeasonPlan.parse(json.loads(row["config_json"])["season_plan"])
    assert {run.member: run.model.registry_id for run in plan.runs} == linked
    assert plan.season == 2026
    assert all(run.issue_dates[-1] <= date(2026, 6, 15) for run in plan.runs)


JUNE_15 = date(2026, 6, 15)


async def _forecast_job_count() -> int:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        return (
            await conn.execute(
                sa.select(sa.func.count()).select_from(jobs).where(jobs.c.job_type == "forecast")
            )
        ).scalar_one()


async def _nothing_happens(monkeypatch, blend_id: str, forecast_id: str) -> None:
    pass


async def _the_forecast_predates_forest_tracking(
    monkeypatch, blend_id: str, forecast_id: str
) -> None:
    """Forecasts saved before the forest's landing was recorded have no such key."""
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        saved = (
            await conn.execute(sa.select(jobs.c.config_json).where(jobs.c.id == forecast_id))
        ).scalar_one()
        config = json.loads(saved)
        del config["blend_day_level_completed_at"]
        await conn.execute(
            sa.update(jobs).where(jobs.c.id == forecast_id).values(config_json=json.dumps(config))
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("history", [_nothing_happens, _the_forecast_predates_forest_tracking])
async def test_updating_a_forecast_with_nothing_new_returns_it_without_starting_a_run(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner, monkeypatch, history
) -> None:
    blend_id, forecast_id = await forecast_a_linked_blend(user_id, monkeypatch, JUNE_15)
    await history(monkeypatch, blend_id, forecast_id)

    response = await client.post(f"/forecasts/{forecast_id}/refresh", headers=as_new_user)

    assert response.status_code == 200
    assert response.json()["up_to_date"] is True
    assert response.json()["forecast"]["id"] == forecast_id
    assert await _forecast_job_count() == 1


async def _an_issue_date_elapses(monkeypatch, blend_id: str, forecast_id: str) -> None:
    monkeypatch.setattr(job_submission, "utc_today", lambda: JUNE_15 + timedelta(days=7))


async def _the_blends_day_level_forest_lands(monkeypatch, blend_id: str, forecast_id: str) -> None:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == blend_id)
            .values(day_level_status="complete", day_level_completed_at="2026-06-15T12:00:00")
        )


async def _a_forest_lands_after_a_forecast_that_predates_forest_tracking(
    monkeypatch, blend_id: str, forecast_id: str
) -> None:
    await _the_forecast_predates_forest_tracking(monkeypatch, blend_id, forecast_id)
    await _the_blends_day_level_forest_lands(monkeypatch, blend_id, forecast_id)


async def _the_forecast_failed(monkeypatch, blend_id: str, forecast_id: str) -> None:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == forecast_id).values(status="failed"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        _an_issue_date_elapses,
        _the_blends_day_level_forest_lands,
        _a_forest_lands_after_a_forecast_that_predates_forest_tracking,
        _the_forecast_failed,
    ],
)
async def test_updating_a_forecast_starts_a_run_once_something_it_scores_changed(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner, monkeypatch, change
) -> None:
    blend_id, forecast_id = await forecast_a_linked_blend(user_id, monkeypatch, JUNE_15)
    await change(monkeypatch, blend_id, forecast_id)

    response = await client.post(f"/forecasts/{forecast_id}/refresh", headers=as_new_user)

    assert response.status_code == 201
    assert response.json()["up_to_date"] is False
    assert response.json()["forecast"]["id"] != forecast_id
    assert await _forecast_job_count() == 2


@pytest.mark.asyncio
async def test_updating_someone_elses_shared_forecast_with_nothing_new_returns_theirs(
    client, user_id: str, _stub_runner, monkeypatch
) -> None:
    from ai_almanac.server.db import get_db

    blend_id, forecast_id = await forecast_a_linked_blend(user_id, monkeypatch, JUNE_15)
    async with get_db() as conn:
        await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id.in_([blend_id, forecast_id]))
            .values(visibility="shared")
        )
    someone_else = {"X-Forwarded-User": f"pytest-{uuid.uuid4()}"}

    response = await client.post(f"/forecasts/{forecast_id}/refresh", headers=someone_else)

    assert response.status_code == 200
    assert response.json()["up_to_date"] is True
    assert response.json()["forecast"]["id"] == forecast_id
    assert response.json()["forecast"]["is_owner"] is False
    assert await _forecast_job_count() == 1


@pytest.mark.asyncio
async def test_a_forecast_before_the_season_starts_is_refused_at_submission(
    client, user_id: str, _stub_runner, monkeypatch
) -> None:
    """With no issue dates yet there is nothing to roll out or score, so the
    job is refused up front instead of failing after it is queued."""
    from datetime import date

    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    monkeypatch.setattr(job_submission, "utc_today", lambda: date(2026, 1, 15))
    obs_id = await seed_source("obs", "IMD India", "gs://data/obs/india", grid_step=0.25)
    aifs_id = await seed_source(
        "model",
        "FuXi India 0.25",
        "gs://data/models/fuxi",
        grid_step=0.25,
        extra_metadata={"forecast_model_id": "fuxi"},
    )
    blend = await create_blend_for_user(
        BlendCreate(
            name="india early",
            obs_dataset_id=obs_id,
            model_ids=[aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        await conn.execute(sa.update(jobs).where(jobs.c.id == blend.id).values(status="complete"))

    with pytest.raises(HTTPException) as exc:
        await job_submission.create_forecast_for_user(
            job_submission.ForecastCreate(blend_id=blend.id),
            user_id,
            attribution=Attribution.by_user(user_id),
        )
    assert exc.value.status_code == 409
    assert "has not started: the first issue date is 1 May 2026" in exc.value.detail


@pytest.mark.parametrize("link", [["aifs"], "", "  "])
def test_malformed_link_on_uninspected_source_counts_as_unlinked(link) -> None:
    cfg = {"model_names": ["remote"], "model_source_ids": ["s1"]}
    sources = {"s1": {"metadata": {"forecast_model_id": link}}}
    assert job_submission.blend_forecast_models(cfg, sources) == {}


@pytest.mark.parametrize(
    ("blend_params", "expected"),
    [
        ({"training_years": "2000:2019", "true_holdout_years": "2020:2022"}, [2020, 2021, 2022]),
        ({"true_holdout_years": "20x0"}, []),
    ],
)
def test_blend_out_reports_true_holdout_years(blend_params: dict, expected: list[int]) -> None:
    from ai_almanac.server.services.job_submission import blend_row_to_out

    row = {
        "id": "b1",
        "status": "complete",
        "created_at": "2026-10-08T00:00:00Z",
        "config_json": json.dumps({"blend_params": blend_params}),
    }

    assert blend_row_to_out(row, None).true_holdout_years == expected


class _RunnerInterruptedMidSubmit:
    """A Modal runner whose spawn is overtaken by something else touching the row."""

    name = "modal"

    def __init__(self, interruption) -> None:  # noqa: ANN001 - test double
        self._interruption = interruption

    async def submit(self, request):  # noqa: ANN001 - test double
        await self._interruption(request.job_id)
        return RunnerHandle(runner="modal", external_id="fc-test")


async def _submit_blend_interrupted_by(
    monkeypatch: pytest.MonkeyPatch, user_id: str, interruption
) -> dict:
    from ai_almanac.server.db import get_db

    runner = _RunnerInterruptedMidSubmit(interruption)
    monkeypatch.setattr(job_submission, "get_job_runner", lambda: runner)
    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    model_id = await seed_source("model", "GenCast", "gs://data/models/gencast")
    out = await create_blend_for_user(
        BlendCreate(
            name="raced blend",
            obs_dataset_id=obs_id,
            model_ids=[model_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().one()
    return dict(row)


@pytest.mark.asyncio
async def test_reconciler_tick_mid_submit_does_not_launch_a_modal_job_locally(
    client, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services import job_manager

    launched: list[str] = []

    async def record_launch(job_id: str) -> None:
        launched.append(job_id)

    async def reconciler_tick(_job_id: str) -> None:
        await job_manager.reconcile_jobs()

    monkeypatch.setattr(job_manager, "launch_job", record_launch)

    row = await _submit_blend_interrupted_by(monkeypatch, user_id, reconciler_tick)

    assert launched == []
    assert row["status"] == "running"


@pytest.mark.asyncio
async def test_cancel_mid_submit_survives_the_submit_and_keeps_the_handle(
    client, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.server.services import job_manager

    async def cancel(job_id: str) -> None:
        await job_manager.signal_cancel(job_id)

    row = await _submit_blend_interrupted_by(monkeypatch, user_id, cancel)

    assert row["status"] == "canceling"
    # The reconciler needs the handle to cancel the call that was spawned.
    assert row["runner_handle"]["external_id"] == "fc-test"


@pytest.mark.asyncio
async def test_forcing_an_update_of_an_up_to_date_forecast_starts_a_run(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner, monkeypatch
) -> None:
    _, forecast_id = await forecast_a_linked_blend(user_id, monkeypatch, JUNE_15)

    response = await client.post(
        f"/forecasts/{forecast_id}/refresh", params={"force": "true"}, headers=as_new_user
    )

    assert response.status_code == 201
    assert response.json()["up_to_date"] is False
    assert response.json()["forecast"]["id"] != forecast_id
    assert await _forecast_job_count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filed_under", "on_sub_districts"), [("ethiopia", True), ("india", False), (None, False)]
)
async def test_a_blend_job_says_outright_whether_it_is_trained_on_sub_districts(
    client, user_id: str, _stub_runner, filed_under: str | None, on_sub_districts: bool
) -> None:
    from ai_almanac.server.db import get_db

    obs_id = await seed_source("obs", "Observations", "gs://data/obs/somewhere")
    model_ids = [
        await seed_source("model", "GenCast", "gs://data/models/gencast"),
        await seed_source("model", "AIFS", "gs://data/models/aifs"),
    ]
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE data_sources SET region = :region WHERE id IN (:obs, :first, :second)"),
            {"region": filed_under, "obs": obs_id, "first": model_ids[0], "second": model_ids[1]},
        )

    out = await create_blend_for_user(
        BlendCreate(
            name="unit choice",
            obs_dataset_id=obs_id,
            model_ids=model_ids,
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )

    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == out.id))).mappings().fetchone()
    assert json.loads(row["config_json"])["use_adm3_domain"] is on_sub_districts


_OUTPUTS_BUCKET = "almanac-job-outputs-test"


def _platform_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_almanac.settings import settings

    monkeypatch.setattr(settings, "gcs_outputs_bucket", _OUTPUTS_BUCKET)


async def _owned_by(user_id: str, *source_ids: str) -> None:
    from ai_almanac.server.db import get_db

    async with get_db() as conn:
        for source_id in source_ids:
            await conn.execute(
                text(
                    "UPDATE data_sources SET owner_id = :owner, visibility = 'private' WHERE id = :id"
                ),
                {"owner": user_id, "id": source_id},
            )


@pytest.mark.asyncio
async def test_a_benchmark_will_not_read_a_saved_source_outside_its_bucket(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd", grid_step=0.25)
    model_id = await seed_source("model", "GraphCast", "gs://gcs://data/models/gc", grid_step=0.25)

    response = await client.post(
        "/jobs",
        headers=as_new_user,
        json={"dataset_id": obs_id, "model_name": model_id, "params": {"region": "india"}},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Data source 'GraphCast' cannot be read"


@pytest.mark.asyncio
async def test_a_benchmark_reads_its_model_from_the_sources_own_location(
    client, user_id: str, as_new_user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_launch(job_id: str) -> None:
        pass

    monkeypatch.setattr("ai_almanac.server.services.local_runner.launch_job", _no_launch)
    obs_id = await seed_source("obs", "IMD", "gs://data/obs/imd", (2019, 2024), 0.25)
    model_id = await seed_source(
        "model",
        "GraphCast",
        "gs://data/models/gc/",
        (2019, 2024),
        0.25,
        extra_metadata={"model_dir": "gs://other-bucket/models"},
    )

    response = await client.post(
        "/jobs",
        headers=as_new_user,
        json={"dataset_id": obs_id, "model_name": model_id, "params": {"region": "india"}},
    )

    assert response.status_code == 201, response.text
    assert response.json()["model_dir"] == "gs://data/models/gc"


@pytest.mark.asyncio
async def test_a_benchmark_will_not_read_a_users_saved_source_in_a_platform_bucket(
    client, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    _platform_bucket(monkeypatch)
    obs_id = await seed_source("obs", "My obs", f"gs://{_OUTPUTS_BUCKET}/some-job")
    await _owned_by(user_id, obs_id)

    with pytest.raises(HTTPException) as exc:
        await job_submission._resolve_obs_dir(obs_id, user_id)

    assert exc.value.status_code == 409
    assert "'My obs'" in exc.value.detail
    assert "platform's own files" in exc.value.detail


@pytest.mark.asyncio
async def test_a_benchmark_will_not_read_a_saved_file_pattern_outside_its_folder(
    client, user_id: str
) -> None:
    from fastapi import HTTPException

    model_id = await seed_source(
        "model", "GenCast", "gs://data/models/gencast", extra_metadata={"file_pattern": "../{}.nc"}
    )

    with pytest.raises(HTTPException) as exc:
        await job_submission._resolve_model_source(model_id, user_id)

    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_a_blend_will_not_read_a_users_saved_model_source_in_a_platform_bucket(
    client, user_id: str, _stub_runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    _platform_bucket(monkeypatch)
    obs_id = await seed_source("obs", "ERA5 India", "gs://data/obs/india")
    model_id = await seed_source("model", "My model", f"gs://{_OUTPUTS_BUCKET}/some-job")
    await _owned_by(user_id, model_id)

    with pytest.raises(HTTPException) as exc:
        await create_blend_for_user(
            BlendCreate(
                name="blend",
                obs_dataset_id=obs_id,
                model_ids=[model_id],
                params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
            ),
            user_id,
            attribution=Attribution.by_user(user_id),
        )

    assert exc.value.status_code == 409
    assert "platform's own files" in exc.value.detail


@pytest.mark.asyncio
async def test_a_forecast_will_not_reread_a_blends_saved_training_files_in_a_platform_bucket(
    client, user_id: str, _stub_runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    _platform_bucket(monkeypatch)
    monkeypatch.setattr(job_submission, "utc_today", lambda: JUNE_15)
    obs_id = await seed_source("obs", "IMD India", "gs://data/obs/india", grid_step=0.25)
    aifs_id = await seed_source("model", "FuXi", "gs://data/models/fuxi", grid_step=0.25)
    await link_forecast_model(aifs_id, "fuxi")
    await _owned_by(user_id, obs_id, aifs_id)
    blend = await create_blend_for_user(
        BlendCreate(
            name="india",
            obs_dataset_id=obs_id,
            model_ids=[aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == blend.id))).mappings().one()
        config = {**json.loads(row["config_json"]), "obs_dir": f"gs://{_OUTPUTS_BUCKET}/some-job"}
        await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == blend.id)
            .values(status="complete", config_json=json.dumps(config))
        )

    with pytest.raises(HTTPException) as exc:
        await job_submission.create_forecast_for_user(
            job_submission.ForecastCreate(blend_id=blend.id),
            user_id,
            attribution=Attribution.by_user(user_id),
        )

    assert exc.value.status_code == 409
    assert "train the blend again" in exc.value.detail


@pytest.mark.asyncio
async def test_a_forecast_on_the_cloud_will_not_reuse_a_blends_s3_training_files(
    client, user_id: str, _stub_runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    from ai_almanac.server.db import get_db

    monkeypatch.setattr(job_submission, "utc_today", lambda: JUNE_15)
    obs_id = await seed_source("obs", "IMD India", "gs://data/obs/india", grid_step=0.25)
    aifs_id = await seed_source("model", "FuXi", "gs://data/models/fuxi", grid_step=0.25)
    await link_forecast_model(aifs_id, "fuxi")
    await _owned_by(user_id, obs_id, aifs_id)
    blend = await create_blend_for_user(
        BlendCreate(
            name="india",
            obs_dataset_id=obs_id,
            model_ids=[aifs_id],
            params=BlendParams(training_years="2019:2024", cv_holdout_years="2024"),
        ),
        user_id,
        attribution=Attribution.by_user(user_id),
    )
    # As saved by a blend trained on this computer from an s3:// folder.
    async with get_db() as conn:
        row = (await conn.execute(sa.select(jobs).where(jobs.c.id == blend.id))).mappings().one()
        config = {**json.loads(row["config_json"]), "obs_dir": "s3://open-data/obs/india"}
        await conn.execute(
            sa.update(jobs)
            .where(jobs.c.id == blend.id)
            .values(status="complete", config_json=json.dumps(config))
        )

    with pytest.raises(HTTPException) as exc:
        await job_submission.create_forecast_for_user(
            job_submission.ForecastCreate(blend_id=blend.id),
            user_id,
            attribution=Attribution.by_user(user_id),
        )

    assert exc.value.status_code == 422
    assert "s3://" in exc.value.detail


def test_a_benchmark_setting_naming_a_file_in_a_platform_bucket_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _platform_bucket(monkeypatch)

    with pytest.raises(job_submission.InvalidBenchmarkSettings, match="nc_mask"):
        job_submission.parse_romp_params({"nc_mask": f"gs://{_OUTPUTS_BUCKET}/job/mask.nc"})


@pytest.mark.asyncio
async def test_a_blend_forecast_over_a_season_that_runs_into_the_next_year_says_why_it_cannot(
    client, user_id: str, as_new_user: dict[str, str], _stub_runner, monkeypatch
) -> None:
    blend_id, _ = await forecast_a_linked_blend(user_id, monkeypatch, JUNE_15)
    winter = {"name": "Winter", "starts": "12-01", "ends": "02-28"}

    response = await client.post(
        "/forecasts", headers=as_new_user, json={"blend_id": blend_id, "season": winter}
    )

    assert response.status_code == 409
    assert response.json()["detail"].startswith(
        "A blend forecasts one calendar year at a time, and the season Winter runs into the "
        "next year."
    )
