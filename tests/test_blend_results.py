"""blend_domain.get_blend_results — pooled summary parsing and artifact read.

A pure parser test plus an integration test that writes a summary CSV to the
local artifact store, indexes it, and confirms the tool returns parsed skill
rows ordered blend-first along with the artifact listing.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from ai_almanac.server.services import benchmark_domain, blend_domain
from ai_almanac.server.services.benchmark_state import BenchmarkScope

_SUMMARY_CSV = (
    "model,auc,brier_skill,auc_week1,auc_week2,auc_week3,auc_week4,auc_later\n"
    "aifs_raw,0.78,0.10,0.88,0.82,0.76,0.72,0.65\n"
    "blended_model,0.82,0.15,0.90,0.85,0.80,0.78,0.70\n"
)

# The real column set the blend writes, so the parser is exercised against the
# shape it actually meets. Values are the Ethiopia aifs+fuxi run, rounded.
_FULL_HEADER = (
    "id,brier,rps,auc,n,lat,lon,pietra,"
    "brier_week1,brier_week2,brier_week3,brier_week4,brier_later,"
    "auc_week1,auc_week2,auc_week3,auc_week4,auc_later,"
    "model,cv_method,brier_skill,rps_skill,AUC diff"
)
_FULL_BLEND = (
    "ALL,0.576,0.479,0.836,26622,,,0.487,"
    "0.088,0.113,0.118,0.119,0.137,"
    "0.890,0.787,0.737,0.716,0.881,"
    "blended_model,global,0.037,0.129,0.62"
)
_FULL_BASELINE = (
    "ALL,0.598,0.551,0.830,26622,,,0.485,"
    "0.091,0.114,0.117,0.120,0.156,"
    "0.886,0.783,0.735,0.714,0.878,"
    "unc_clim_raw,global,0.0,0.0,0.0"
)


def _full_csv(*rows: str) -> str:
    return "\n".join([_FULL_HEADER, *rows]) + "\n"


def test_parse_pooled_summary_orders_blend_first() -> None:
    rows = blend_domain._parse_pooled_summary(_SUMMARY_CSV)
    assert [r["model"] for r in rows] == ["blended_model", "aifs_raw"]
    blend = rows[0]
    assert blend["is_blend"] is True
    assert blend["auc"] == 0.82
    assert blend["brier_skill"] == 0.15
    assert blend["auc_by_lead"] == [0.90, 0.85, 0.80, 0.78, 0.70]

    with_forest = _SUMMARY_CSV.replace(
        "aifs_raw,", "blended_forest,0.84,0.18,0.91,0.86,0.81,0.79,0.71\naifs_raw,"
    )
    rows = blend_domain._parse_pooled_summary(with_forest)
    assert [(r["model"], r["is_blend"]) for r in rows] == [
        ("blended_model", True),
        ("blended_forest", True),
        ("aifs_raw", False),
    ]


def test_parse_pooled_summary_handles_empty() -> None:
    assert blend_domain._parse_pooled_summary("") == []
    assert blend_domain._parse_pooled_summary("model,auc\n") == []


def test_parse_pooled_summary_keeps_pooled_scores() -> None:
    """The Ranked Probability Skill Score is the metric that shows the blend's edge."""
    rows = blend_domain._parse_pooled_summary(_full_csv(_FULL_BLEND, _FULL_BASELINE))
    blend = rows[0]
    assert blend["rps_skill"] == 0.129
    assert blend["rps"] == 0.479
    assert blend["brier"] == 0.576
    assert blend["pietra"] == 0.487
    assert blend["observations"] == 26622
    assert blend["brier_by_lead"] == [0.088, 0.113, 0.118, 0.119, 0.137]


def test_parse_pooled_summary_flags_the_baseline_and_scores_it_at_zero() -> None:
    rows = blend_domain._parse_pooled_summary(_full_csv(_FULL_BLEND, _FULL_BASELINE))
    baselines = [r for r in rows if r["is_baseline"]]
    assert [r["model"] for r in baselines] == ["unc_clim_raw"]
    assert baselines[0]["brier_skill_by_lead"] == [0.0, 0.0, 0.0, 0.0, 0.0]


def test_parse_pooled_summary_derives_per_lead_brier_skill() -> None:
    rows = blend_domain._parse_pooled_summary(_full_csv(_FULL_BLEND, _FULL_BASELINE))
    blend = rows[0]
    assert blend["brier_skill_by_lead"][0] == pytest.approx(1 - 0.088 / 0.091)
    # Week 3 is genuinely negative — the blend is slightly worse than climatology
    # there, and the chart has to be able to show that.
    assert blend["brier_skill_by_lead"][2] == pytest.approx(1 - 0.118 / 0.117)
    assert blend["brier_skill_by_lead"][2] < 0


@pytest.mark.parametrize(
    "rows",
    [
        (_FULL_BLEND,),
        (_FULL_BLEND, _FULL_BASELINE.replace("0.091,0.114,0.117,0.120,0.156", "0,0,0,0,0")),
    ],
    ids=["no baseline", "zero baseline brier"],
)
def test_parse_pooled_summary_without_a_usable_baseline_yields_no_lead_skill(
    rows: tuple[str, ...],
) -> None:
    """Inventing a reference would silently change what the numbers claim."""
    parsed = blend_domain._parse_pooled_summary(_full_csv(*rows))
    assert parsed[0]["brier_skill_by_lead"] == [None] * 5
    assert parsed[0]["brier_by_lead"][0] == 0.088


def test_assistant_distinguishes_forecast_cases_from_location_years() -> None:
    header = _FULL_HEADER + ",n_locations,n_years,n_issue_dates,n_location_years"
    row = _FULL_BLEND.replace("26622", "252") + ",12,7,21,84"
    [blend] = blend_domain._parse_pooled_summary(f"{header}\n{row}")
    assert blend["forecast_cases"] == 252
    assert blend["n_location_years"] == 84
    assert blend["n_years"] == 7


def test_sparse_auc_preserves_other_leads_and_the_pooled_scores() -> None:
    sparse = _FULL_BLEND.replace("26622", "12").replace("0.890,0.787,0.737", ",0.787,NaN")
    [blend] = blend_domain._parse_pooled_summary(_full_csv(sparse))
    assert blend["observations"] == 12
    assert blend["auc_by_lead"] == [None, 0.787, None, 0.716, 0.881]
    assert blend["rps_skill"] == 0.129


def test_parse_pooled_summary_treats_blanks_as_missing() -> None:
    """pandas writes NaN as an empty string; float('') must not become 0.0."""
    blanks = "ALL,,,0.7,,,,,0.1,0.1,0.1,0.1,0.1,0.7,0.6,0.55,0.54,0.6,blended_model,global,,,"
    rows = blend_domain._parse_pooled_summary(_full_csv(blanks))
    assert rows[0]["rps"] is None
    assert rows[0]["rps_skill"] is None
    assert rows[0]["pietra"] is None
    assert rows[0]["observations"] is None


async def _insert_blend_job(
    user_id: str, job_id: str, status: str = "complete", config: dict | None = None
) -> None:
    from ai_almanac.server.db import get_db

    now = datetime.now(UTC).isoformat()
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, job_type, status, "
                "config_json, created_at) VALUES (:id, :uid, 'obs-1', 'blend', "
                ":status, :config, :now)"
            ),
            {
                "id": job_id,
                "uid": user_id,
                "status": status,
                "config": json.dumps(config or {}),
                "now": now,
            },
        )


async def _index_artifact(job_id: str, kind: str, filename: str, size: int) -> None:
    from ai_almanac.server.db import get_db

    now = datetime.now(UTC).isoformat()
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO job_artifacts (id, job_id, kind, filename, media_type, "
                "size_bytes, checksum, storage_key, created_at) VALUES "
                "(:id, :job_id, :kind, :filename, 'text/csv', :size, 'x', :key, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "job_id": job_id,
                "kind": kind,
                "filename": filename,
                "size": size,
                "key": f"{job_id}/{kind}/{filename}",
                "now": now,
            },
        )


@pytest.mark.asyncio
async def test_get_blend_results_reads_summary(client, user_id: str) -> None:
    from ai_almanac.server.services.storage import get_storage

    job_id = str(uuid.uuid4())
    await _insert_blend_job(
        user_id,
        job_id,
        config={
            "blend_params": {
                "cutoff_month_day": "08-01",
                "issue_end_month_day": "10-31",
                "ref_onset_month_day": "08-10",
                "fixed_cutoff_month_day": "08-10",
            }
        },
    )

    storage = get_storage()
    path = storage.result_file_path(job_id, "output", "summary_models_pooled.csv")
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_SUMMARY_CSV)
    await _index_artifact(job_id, "output", "summary_models_pooled.csv", len(_SUMMARY_CSV))

    scope = BenchmarkScope(kind="blend_setup", key="setup")
    result = await blend_domain.get_blend_results(job_id, user_id, scope)

    assert result["job_id"] == job_id
    assert result["skill"][0]["is_blend"] is True
    assert result["calendar"] == {
        "first_issue": "08-01",
        "last_issue": "10-31",
        "earliest_onset": "08-10",
        "member_onset": "08-10",
    }
    assert "forecast case" in result["sample_unit"]
    assert any(a["filename"] == "summary_models_pooled.csv" for a in result["artifacts"])


def _write_artifact(job_id: str, filename: str, body: str) -> None:
    from ai_almanac.server.services.storage import get_storage

    path = get_storage().result_file_path(job_id, "output", filename)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


@pytest.mark.asyncio
async def test_blend_summary_serves_the_requested_csv(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = str(uuid.uuid4())
    await _insert_blend_job(user_id, job_id, config={"blend_params": {"mok_month_day": "06-08"}})
    yearly_csv = "year,model,cv_method,brier,rps,auc\n2019,blended_model,global,0.5,0.4,0.8\n"
    # The per-cell summary shares the pooled prefix's stem, and the yearly
    # table has a pickle twin; neither may be served in place of the CSV asked for.
    files = {
        "summary_models.csv": "id,model\nALL,blended_model\n",
        "summary_models_pooled.csv": _SUMMARY_CSV,
        "yearly_metrics_global.pkl": "not a csv",
        "yearly_metrics_global.csv": yearly_csv,
    }
    for filename, body in files.items():
        _write_artifact(job_id, filename, body)
        await _index_artifact(job_id, "output", filename, len(body))

    pooled = await client.get(f"/jobs/{job_id}/blend-summary", headers=as_new_user)
    yearly = await client.get(
        f"/jobs/{job_id}/blend-summary", params={"table": "yearly"}, headers=as_new_user
    )
    unknown = await client.get(
        f"/jobs/{job_id}/blend-summary", params={"table": "../secrets"}, headers=as_new_user
    )

    assert pooled.json()["csv"] == _SUMMARY_CSV
    assert pooled.json()["calendar"] == {
        "first_issue": "05-01",
        "last_issue": "07-31",
        "earliest_onset": "06-08",
        "member_onset": None,
    }
    assert yearly.json()["csv"] == yearly_csv
    assert unknown.status_code == 422


@pytest.mark.asyncio
async def test_get_blend_results_rejects_incomplete(client, user_id: str) -> None:
    job_id = str(uuid.uuid4())
    await _insert_blend_job(user_id, job_id, status="running")
    scope = BenchmarkScope(kind="blend_setup", key="setup")
    result = await blend_domain.get_blend_results(job_id, user_id, scope)
    assert "not complete" in result["error"]


@pytest.mark.asyncio
async def test_job_tools_describe_blend_configuration(client, user_id: str) -> None:
    job_id = str(uuid.uuid4())
    await _insert_blend_job(
        user_id,
        job_id,
        config={
            "job_type": "blend",
            "blend_name": "Ethiopia AIFS + FuXi",
            "model_names": ["aifs", "fuxi"],
            "model_source_ids": ["src-aifs", "src-fuxi"],
            "region_id": "ethiopia",
            "forecast_years": [2015, 2016],
            "blend_params": {
                "training_years": "2015-2016",
                "cv_holdout_years": "2016",
                "focus_area": {"level": "adm2", "units": ["Tigray"], "geometry": {}},
            },
            "warnings": ["Past seasons only"],
        },
    )
    scope = BenchmarkScope(kind="blend_setup", key="setup")

    info = json.loads(await benchmark_domain._exec_get_job_info({"job_id": job_id}, user_id, scope))
    listing = json.loads(await benchmark_domain._exec_list_jobs({}, user_id, scope))

    assert info["blend_name"] == "Ethiopia AIFS + FuXi"
    assert info["model_names"] == ["aifs", "fuxi"]
    assert info["region_id"] == "ethiopia"
    assert info["blend_params"]["cv_holdout_years"] == "2016"
    assert "geometry" not in info["blend_params"]["focus_area"]
    assert info["warnings"] == ["Past seasons only"]
    listed = next(job for job in listing if job["job_id"] == job_id)
    assert listed["blend_name"] == "Ethiopia AIFS + FuXi"
    assert listed["region"] == "ethiopia"


_CELLS_CSV = (
    "id,brier,rps,auc,n,lat,lon,model\n"
    "10.00_33.00,0.50,0.40,0.70,24,,,blended_model\n"
    "10.00_33.00,0.40,0.20,0.72,24,,,blended_forest\n"
    "10.00_33.00,1.00,0.80,0.65,24,,,unc_clim_raw\n"
)


async def _cell_metrics(client, as_new_user: dict[str, str], job_id: str, **params: str):
    return await client.get(
        f"/jobs/{job_id}/blend-cell-metrics", params=params, headers=as_new_user
    )


@pytest.mark.asyncio
async def test_blend_cell_metrics_serves_the_requested_blend(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = str(uuid.uuid4())
    await _insert_blend_job(user_id, job_id)
    _write_artifact(job_id, "summary_models_fixed_cutoff.csv", _CELLS_CSV)
    await _index_artifact(job_id, "output", "summary_models_fixed_cutoff.csv", len(_CELLS_CSV))

    default = (await _cell_metrics(client, as_new_user, job_id)).json()
    forest = (await _cell_metrics(client, as_new_user, job_id, model="blended_forest")).json()
    unknown = await _cell_metrics(client, as_new_user, job_id, model="aifs_raw")

    def rps(body: dict) -> float:
        grid = next(g for g in body["grids"] if g["metric"] == "ranked_probability_skill_score")
        return grid["values"][0][0]

    assert default["blend_model"] == "blended_model"
    assert rps(default) == pytest.approx(0.5)
    assert forest["blend_model"] == "blended_forest"
    assert rps(forest) == pytest.approx(0.75)
    assert default["available_models"] == ["blended_model", "blended_forest"]
    assert unknown.status_code == 422


@pytest.mark.asyncio
async def test_blend_cell_metrics_without_a_summary_offers_no_blend(
    client, user_id: str, as_new_user: dict[str, str]
) -> None:
    job_id = str(uuid.uuid4())
    await _insert_blend_job(user_id, job_id)

    body = (await _cell_metrics(client, as_new_user, job_id, model="blended_forest")).json()

    assert body["grids"] == [] and body["available_models"] == []


@pytest.mark.asyncio
async def test_a_failed_job_reads_as_a_successful_lookup(client, user_id: str) -> None:
    """The chat marks a tool call failed when its result has an ``error``; looking up
    a job that failed is not a failed lookup."""
    from ai_almanac.server.db import get_db

    job_id = str(uuid.uuid4())
    await _insert_blend_job(user_id, job_id, status="failed")
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE jobs SET error = 'Out of memory' WHERE id = :id"), {"id": job_id}
        )
    scope = BenchmarkScope(kind="blend_setup", key="setup")

    info = json.loads(await benchmark_domain._exec_get_job_info({"job_id": job_id}, user_id, scope))

    assert "error" not in info
    assert (info["status"], info["failure"]) == ("failed", "Out of memory")
