"""skill_scores service — ROMP skill-score CSV parsing and the job endpoint.

Pure parser tests over literal CSVs (including the blank-cell form pandas
writes for NaN, and model names containing underscores), a service test over a
fake storage backend, and endpoint tests covering the probabilistic,
deterministic-empty, and incomplete-job cases.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from ai_almanac.server.services import skill_scores

_OVERALL_CSV = (
    "Fair_Brier_Score,Fair_Brier_Skill_Score,Fair_RPS,Fair_RPS_Skill_Score,AUC,AUC_ref\n"
    "0.1234,0.2100,0.0890,0.1500,0.8200,0.5100\n"
)

_BINNED_CSV = (
    "Bin,clean_bins,Fair_Brier_Skill_Score,AUC,AUC_ref,"
    "Fair_Brier_Score_Forecast,Fair_Brier_Score_Climatology\n"
    "Days 1-5,1-5,0.31,0.88,0.52,0.09,0.13\n"
    "Days 6-10,6-10,0.18,0.79,0.51,0.11,0.14\n"
    "Days 11-15,11-15,,,,,\n"
)


# ---------------------------------------------------------------------------
# Pure parsers
# ---------------------------------------------------------------------------


def test_parse_overall_maps_to_romp_yaml_ids() -> None:
    scores = skill_scores.parse_overall_csv(_OVERALL_CSV)
    assert scores == {
        "brier_score": 0.1234,
        "brier_skill_score": 0.21,
        "ranked_probability_score": 0.089,
        "ranked_probability_skill_score": 0.15,
        "auc": 0.82,
        "auc_ref": 0.51,
    }


def test_parse_overall_handles_empty() -> None:
    assert skill_scores.parse_overall_csv("") == {}
    assert skill_scores.parse_overall_csv("Fair_Brier_Score,AUC\n") == {}


def test_parse_binned_extracts_lead_days_and_blank_cells() -> None:
    bins = skill_scores.parse_binned_csv(_BINNED_CSV)
    assert [b.label for b in bins] == ["1-5", "6-10", "11-15"]
    assert [b.lead_day_min for b in bins] == [1, 6, 11]
    assert [b.lead_day_max for b in bins] == [5, 10, 15]
    assert bins[0].brier_skill_score == 0.31
    assert bins[0].auc == 0.88
    # pandas writes NaN as an empty cell; it must survive as None, not 0.0.
    assert bins[2].brier_skill_score is None
    assert bins[2].auc is None
    assert bins[2].brier_score_climatology is None


def test_parse_binned_sorts_by_lead_day_not_lexically() -> None:
    scrambled = (
        "Bin,clean_bins,Fair_Brier_Skill_Score,AUC,AUC_ref,"
        "Fair_Brier_Score_Forecast,Fair_Brier_Score_Climatology\n"
        "Days 11-15,11-15,0.1,0.7,0.5,0.1,0.1\n"
        "Days 1-5,1-5,0.3,0.9,0.5,0.1,0.1\n"
    )
    assert [b.lead_day_min for b in skill_scores.parse_binned_csv(scrambled)] == [1, 11]


def test_parse_binned_drops_tail_bins() -> None:
    with_tails = (
        "Bin,clean_bins,Fair_Brier_Skill_Score,AUC,AUC_ref,"
        "Fair_Brier_Score_Forecast,Fair_Brier_Score_Climatology\n"
        "Before day 1,Before day 1,0.1,0.7,0.5,0.1,0.1\n"
        "Days 1-5,1-5,0.3,0.9,0.5,0.1,0.1\n"
        "After day 30,After day 30,0.1,0.7,0.5,0.1,0.1\n"
    )
    assert [b.label for b in skill_scores.parse_binned_csv(with_tails)] == ["1-5"]


def test_non_finite_and_unparseable_cells_read_as_missing() -> None:
    overall = "Fair_Brier_Score,Fair_Brier_Skill_Score,AUC,AUC_ref\nnan,inf,  ,0.5\n"
    assert skill_scores.parse_overall_csv(overall) == {
        "brier_score": None,
        "brier_skill_score": None,
        "auc": None,
        "auc_ref": 0.5,
    }
    binned = (
        "Bin,clean_bins,Fair_Brier_Skill_Score,AUC,AUC_ref,"
        "Fair_Brier_Score_Forecast,Fair_Brier_Score_Climatology\n"
        "Days 1-5,1-5,-inf,nan,n/a,0.1,0.1\n"
    )
    (only,) = skill_scores.parse_binned_csv(binned)
    assert (only.brier_skill_score, only.auc, only.auc_ref) == (None, None, None)


# ---------------------------------------------------------------------------
# Service over a fake backend
# ---------------------------------------------------------------------------


class FakeStorage:
    """Minimal duck-typed storage exposing only what the service touches."""

    def __init__(self, files: dict[str, str]) -> None:
        self._files = files

    def list_result_files(self, job_id: str) -> list[tuple[str, str]]:
        return [("output", name) for name in sorted(self._files)]

    def read_result_text(self, job_id: str, kind: str, filename: str) -> str | None:
        if kind != "output":
            return None
        return self._files.get(filename)


@pytest.mark.parametrize(
    ("filename", "model", "window"),
    [
        ("overall_skill_scores_fuxi_1-15.csv", "fuxi", "1-15"),
        # Model tokens contain underscores — romp_safe_model_name collapses
        # whitespace runs to "_", so a naive split() would mangle these.
        ("overall_skill_scores_AIFS_Single_v2_1-15.csv", "AIFS_Single_v2", "1-15"),
        # Legacy comma-separated window token reads as the current form.
        ("overall_skill_scores_fuxi_1,15.csv", "fuxi", "1-15"),
    ],
)
def test_skill_files_are_grouped_by_the_model_and_window_in_their_name(
    filename: str, model: str, window: str
) -> None:
    storage = FakeStorage({filename: _OVERALL_CSV})
    result = skill_scores.compute_job_skill_scores("job-1", storage)  # type: ignore[arg-type]
    assert [(w.model, w.window) for w in result.windows] == [(model, window)]


def test_files_that_are_not_skill_csvs_are_ignored() -> None:
    storage = FakeStorage(
        {
            "spatial_metrics_fuxi_1-15.nc": "binary",
            "overall_skill_scores_fuxi.csv": _OVERALL_CSV,
            "summary_models_pooled.csv": _OVERALL_CSV,
        }
    )
    result = skill_scores.compute_job_skill_scores("job-1", storage)  # type: ignore[arg-type]
    assert result.windows == []


def test_compute_groups_by_model_and_window() -> None:
    storage = FakeStorage(
        {
            "overall_skill_scores_AIFS_Single_1-15.csv": _OVERALL_CSV,
            "binned_skill_scores_AIFS_Single_1-15.csv": _BINNED_CSV,
            "overall_skill_scores_AIFS_Single_16-30.csv": _OVERALL_CSV,
            "spatial_metrics_AIFS_Single_1-15.nc": "not a csv",
        }
    )
    result = skill_scores.compute_job_skill_scores("job-1", storage)  # type: ignore[arg-type]

    assert [(w.model, w.window) for w in result.windows] == [
        ("AIFS_Single", "1-15"),
        ("AIFS_Single", "16-30"),
    ]
    first = result.windows[0]
    assert first.overall["auc"] == 0.82
    assert len(first.bins) == 3
    # Only the overall CSV exists for the second window.
    assert result.windows[1].bins == []


def test_compute_sorts_windows_numerically() -> None:
    storage = FakeStorage(
        {
            "overall_skill_scores_m_16-30.csv": _OVERALL_CSV,
            "overall_skill_scores_m_1-15.csv": _OVERALL_CSV,
        }
    )
    result = skill_scores.compute_job_skill_scores("job-1", storage)  # type: ignore[arg-type]
    assert [w.window for w in result.windows] == ["1-15", "16-30"]


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


_RUN_ID = "group-1"


async def _insert_job(user_id: str, job_id: str, status: str = "complete") -> None:
    """Insert a job carrying _RUN_ID.

    The run_id matters for the LLM-tool tests: a `benchmark_run_group` scope
    filters on `jobs.run_id == scope.key` (`benchmark_domain._scope_conditions`),
    so a job without one is invisible to the tool.
    """
    from ai_almanac.server.db import get_db

    now = datetime.now(UTC).isoformat()
    async with get_db() as conn:
        await conn.execute(
            text(
                "INSERT INTO jobs (id, user_id, dataset_id, job_type, status, "
                "config_json, run_id, created_at) VALUES (:id, :uid, 'obs-1', 'benchmark', "
                ":status, '{}', :run_id, :now)"
            ),
            {
                "id": job_id,
                "uid": user_id,
                "status": status,
                "run_id": _RUN_ID,
                "now": now,
            },
        )


def _write_output(job_id: str, filename: str, body: str) -> None:
    from ai_almanac.server.services.storage import get_storage

    path = get_storage().result_file_path(job_id, "output", filename)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


@pytest.mark.asyncio
async def test_endpoint_returns_parsed_scores(client, user_id: str, as_new_user) -> None:
    job_id = str(uuid.uuid4())
    await _insert_job(user_id, job_id)
    _write_output(job_id, "overall_skill_scores_fuxi_1-15.csv", _OVERALL_CSV)
    _write_output(job_id, "binned_skill_scores_fuxi_1-15.csv", _BINNED_CSV)

    resp = await client.get(f"/jobs/{job_id}/skill-scores", headers=as_new_user)
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] == job_id
    assert len(body["windows"]) == 1
    window = body["windows"][0]
    assert window["model"] == "fuxi"
    assert window["window"] == "1-15"
    assert window["overall"]["brier_skill_score"] == 0.21
    assert [b["label"] for b in window["bins"]] == ["1-5", "6-10", "11-15"]
    assert window["bins"][2]["auc"] is None


@pytest.mark.asyncio
async def test_endpoint_returns_empty_not_404(client, user_id: str, as_new_user) -> None:
    """A deterministic job has no skill CSVs; that is empty, not an error."""
    job_id = str(uuid.uuid4())
    await _insert_job(user_id, job_id)

    resp = await client.get(f"/jobs/{job_id}/skill-scores", headers=as_new_user)
    assert resp.status_code == 200
    assert resp.json()["windows"] == []


@pytest.mark.asyncio
async def test_endpoint_rejects_incomplete(client, user_id: str, as_new_user) -> None:
    job_id = str(uuid.uuid4())
    await _insert_job(user_id, job_id, status="running")

    resp = await client.get(f"/jobs/{job_id}/skill-scores", headers=as_new_user)
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# LLM tool
# ---------------------------------------------------------------------------


def _scope():
    from ai_almanac.server.services.benchmark_state import BenchmarkScope

    return BenchmarkScope(kind="benchmark_run_group", key="group-1")


@pytest.mark.asyncio
async def test_llm_tool_returns_scores_with_interpretation_notes(client, user_id: str) -> None:
    from ai_almanac.server.services import benchmark_domain

    job_id = str(uuid.uuid4())
    await _insert_job(user_id, job_id)
    _write_output(job_id, "overall_skill_scores_fuxi_1-15.csv", _OVERALL_CSV)
    _write_output(job_id, "binned_skill_scores_fuxi_1-15.csv", _BINNED_CSV)

    result = await benchmark_domain.get_skill_scores(job_id, user_id, _scope())

    assert result["windows"][0]["overall"]["auc"] == 0.82
    # The notes exist so the model doesn't have to infer the semantics — and in
    # particular doesn't read an uncomputed metric as a passing one.
    assert {"scores_are_fair", "reference", "not_computed"} <= result["notes"].keys()
    assert "Reliability" in result["notes"]["not_computed"]


_OVERALL_WITH_CLIM_CSV = (
    "Fair_Brier_Score,Fair_Brier_Score_Climatology,Fair_Brier_Skill_Score,"
    "Fair_RPS,Fair_RPS_Climatology,Fair_RPS_Skill_Score,AUC,AUC_ref\n"
    "0.1100,0.1600,0.3125,0.0800,0.1200,0.3333,0.8400,0.5200\n"
)

_RELIABILITY_CSV = (
    "Bin_Range,Bin_Lower,Bin_Upper,N_Forecasts,Mean_Forecast_Prob,"
    "Observed_Frequency,Frequency,Error_Bar\n"
    "0.0-0.1,0.0,0.1,100,0.050,0.060,0.500,0.024\n"
    "0.5-0.6,0.5,0.6,100,0.550,0.510,0.500,0.050\n"
    "0.9-1.0,0.9,1.0,0,,,0.000,\n"
)

_RELIABILITY_LEGACY_CSV = (
    "Bin_Range,N_Forecasts,Mean_Forecast_Prob,Observed_Frequency,Frequency,Error_Bar\n"
    "0.2-0.3,40,0.240,0.250,1.000,0.068\n"
)


def test_parse_overall_includes_climatology_reference_columns() -> None:
    scores = skill_scores.parse_overall_csv(_OVERALL_WITH_CLIM_CSV)
    assert scores["brier_score_climatology"] == 0.16
    assert scores["ranked_probability_score_climatology"] == 0.12


def test_parse_reliability_csv_with_explicit_and_fallback_bounds() -> None:
    bins = skill_scores.parse_reliability_csv(_RELIABILITY_CSV)
    assert len(bins) == 3
    assert bins[0].bin_lower == 0.0
    assert bins[0].bin_upper == 0.1
    assert bins[0].n_forecasts == 100
    assert bins[0].mean_forecast_prob == 0.05
    assert bins[0].observed_frequency == 0.06
    assert bins[2].n_forecasts == 0
    assert bins[2].mean_forecast_prob is None
    assert bins[2].error_bar is None

    legacy_bins = skill_scores.parse_reliability_csv(_RELIABILITY_LEGACY_CSV)
    assert len(legacy_bins) == 1
    assert (legacy_bins[0].bin_lower, legacy_bins[0].bin_upper) == (0.2, 0.3)


def test_compute_parses_reliability_and_run_metadata() -> None:
    import json

    meta = {
        "onset_rule": "moron_robertson",
        "onset_rule_params": {"wet_days": 5, "follow_days": 30},
        "onset_rule_fingerprint": "abc1234567",
        "momp_version": "0.5.0",
        "onset_percentage_threshold": 0.6,
    }
    storage = FakeStorage(
        {
            "overall_skill_scores_fuxi_1-15.csv": _OVERALL_WITH_CLIM_CSV,
            "binned_skill_scores_fuxi_1-15.csv": _BINNED_CSV,
            "reliability_fuxi_1-15.csv": _RELIABILITY_CSV,
            "run_metadata_fuxi.json": json.dumps(meta),
        }
    )

    result = skill_scores.compute_job_skill_scores("job-1", storage)  # type: ignore[arg-type]

    assert result.onset_rule == "moron_robertson"
    assert result.onset_rule_params == {"wet_days": 5, "follow_days": 30}
    assert result.onset_rule_fingerprint == "abc1234567"
    assert result.momp_version == "0.5.0"
    assert result.onset_percentage_threshold == 0.6
    assert len(result.windows[0].reliability) == 3
    assert result.windows[0].overall["brier_score_climatology"] == 0.16


@pytest.mark.asyncio
async def test_llm_tool_summarizes_reliability_and_updates_not_computed_note(
    client, user_id: str
) -> None:
    from ai_almanac.server.services import benchmark_domain

    job_id = str(uuid.uuid4())
    await _insert_job(user_id, job_id)
    _write_output(job_id, "overall_skill_scores_fuxi_1-15.csv", _OVERALL_WITH_CLIM_CSV)
    _write_output(job_id, "binned_skill_scores_fuxi_1-15.csv", _BINNED_CSV)
    _write_output(job_id, "reliability_fuxi_1-15.csv", _RELIABILITY_CSV)

    result = await benchmark_domain.get_skill_scores(job_id, user_id, _scope())

    win = result["windows"][0]
    assert win["calibration_summary"]["total_forecasts"] == 200
    assert win["calibration_summary"]["populated_bins"] == 2
    assert win["calibration_summary"]["weighted_mean_abs_error"] == pytest.approx(0.025)
    assert "Reliability" not in result["notes"]["not_computed"]
    assert "reliability" in result["notes"]


def test_probabilistic_stub_outputs_round_trip(tmp_path) -> None:
    from ai_almanac.server.services import metrics, stub_outputs
    from ai_almanac.server.services.storage import LocalStorage

    storage = LocalStorage(tmp_path / "uploads", tmp_path / "jobs")
    job_id = "stub-prob-1"
    out_dir_raw, _ = storage.job_output_uri(job_id)
    out_dir = tmp_path / "jobs" / job_id / "output"
    lat, lon = [8.0, 9.0], [38.0, 39.0]
    cfg = {"romp_params": {"onset_rule": "legacy", "onset_percentage_threshold": 0.55}}

    for window in stub_outputs.WINDOWS:
        stub_outputs.write_skill_score_csvs(out_dir, "aifs", window)
        stub_outputs.write_metric_nc(
            out_dir / f"spatial_metrics_aifs_{window}.nc", lat, lon, "aifs", window, config=cfg
        )
        stub_outputs.write_metric_nc(
            out_dir / f"spatial_metrics_climatology_{window}.nc",
            lat,
            lon,
            "climatology",
            window,
            config=cfg,
        )
    stub_outputs.write_climatology_onset_nc(out_dir, lat, lon)
    stub_outputs.write_run_metadata(out_dir, "aifs", config=cfg)

    scores = skill_scores.compute_job_skill_scores(job_id, storage)
    assert len(scores.windows) == 2
    assert len(scores.windows[0].reliability) == 10
    assert "brier_score_climatology" in scores.windows[0].overall
    assert "ranked_probability_score_climatology" in scores.windows[0].overall
    assert scores.onset_percentage_threshold == 0.55

    grids = metrics.build_job_grids(job_id, storage)
    assert any(
        g.model == "climatology"
        and g.window == "climatology"
        and g.metric == "climatology_onset_doy"
        and g.unit == "day_of_year"
        for g in grids.grids
    )
    cell = metrics.compute_job_cell(job_id, storage, "aifs", "1-15", 8.0, 38.0)
    assert cell.climatology_onset_doy is not None
