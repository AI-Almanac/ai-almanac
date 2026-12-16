"""Exercise both real packages in the managed environment via test_blend_fixture_smoke."""

import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd

MODELS = ["alpha", "beta"]
YEARS = list(range(2015, 2022))


def check_onsets(workflow):
    from python.prepare_data.nc_utils import (
        process_ground_truth_rainfall_id,
        process_rainfall_forecast_id,
    )

    issue = pd.Timestamp("2020-05-18")
    obs = pd.DataFrame(
        {"id": "13_39", "year": 2020, "time": pd.date_range("2020-05-01", periods=100), "rain": 8.0}
    )
    forecasts = pd.DataFrame(
        [
            {
                "id": "13_39",
                "time": issue,
                "year": 2020,
                **{f"rain_day_{k}": 8.0 for k in range(1, 46)},
            }
        ]
    )
    for ref, legacy in [("05-20", False), ("06-01", False), ("06-08", False), ("06-08", True)]:
        params = (
            {"mok_month_day": ref}
            if legacy
            else {"ref_onset_month_day": ref, "fixed_cutoff_month_day": ref}
        )
        prep = workflow._intermediate_prep_kwargs(params)
        options = workflow._forecast_options(
            {**workflow.ONSET_RULE, "cutoff_month_day": "05-01"},
            1,
            45,
            prep.get("fixed_cutoff_month_day"),
        )
        spec = {"options": options, "input": {"wide_prefix": "rain", "value_col": "rain"}}
        reference = workflow._ref_onset_for(prep["ref_onset_month_day"])
        observed = process_ground_truth_rainfall_id(
            obs, spec, ref_onset_dt=reference, thr_dt=20.0, value_col="rain"
        )["wide"]
        predicted = process_rainfall_forecast_id(
            forecasts, spec, ref_onset_dt=reference, thr_dt=20.0
        )["wide"]
        assert pd.Timestamp(observed["onset_date"].iloc[0]) == pd.Timestamp(f"2020-{ref}")
        expected = pd.Timestamp("2020-06-02" if legacy else f"2020-{ref}")
        assert predicted[f"predicted_prob_fixed_cutoff_day_{(expected - issue).days}"].iloc[0] == 1


def synthetic_cases(years, offsets):
    from python.prepare_data.climatology_utils import build_issue_grid

    rng = np.random.default_rng(812)
    for year in years:
        dates = build_issue_grid(year, year, "08-01", "10-31")["time"]
        for cell in range(12):
            onset = pd.Timestamp(f"{year}-08-11") + pd.Timedelta(days=int(rng.integers(2, 39)))
            for offset in offsets:
                row = {
                    "id": f"{10 + cell / 4:.2f}_39.00",
                    "time": pd.Timestamp(dates.iloc[offset]),
                    "year": year,
                    "true_onset_date": onset,
                }
                for prefix in ["clim", "clim_unc", *MODELS]:
                    for day, value in enumerate(rng.dirichlet(np.ones(46))):
                        row[f"{prefix}_p_onset_day_{day}"] = value
                for model in MODELS:
                    for day, value in enumerate(rng.dirichlet(np.ones(46))):
                        row[f"{model}_p_onset_fixed_cutoff_day_{day}"] = value
                for model in MODELS:
                    row[f"{model}_onset_thresh"] = 20.0
                    for day in range(1, 46):
                        row[f"{model}_rain_mean_day_{day}"] = rng.uniform(0, 18)
                yield row


def check_counts(path, model):
    table = pd.read_csv(path)
    row = table[(table.model == model) & (table.id == "ALL")].iloc[0]
    assert (row.n, row.n_locations, row.n_years, row.n_issue_dates, row.n_location_years) == (
        252,
        12,
        7,
        21,
        84,
    )


def check_training(workflow, root):
    from python.blending_process.blend_evaluation_utils import compute_cell_metrics_fast

    combined = root / "combined.pkl"
    pd.DataFrame(synthetic_cases(YEARS, [0, 5, 9])).to_pickle(combined)
    args = {
        "combined_wide_path": str(combined),
        "model_names": MODELS,
        "training_years": YEARS[:-1],
        "cv_holdout_years": YEARS[:-1],
        "true_holdout_years": YEARS[-1:],
    }
    trained = workflow.train_blending_model_bundle.local(None, **args, cores=1)
    assert trained["manifest"]["ok"], trained["manifest"]["stderr_tail"]
    weekly = Path(trained["output_dir"])
    check_counts(next(weekly.glob("summary_models_pooled*.csv")), "blended_model")
    cv = pd.read_pickle(next(weekly.glob("cv_preds_blended_model*.pkl")))
    small = cv[cv.year == 2015].groupby("id").head(1)
    scores = compute_cell_metrics_fast(small)
    pooled = scores[scores.id == "ALL"].iloc[0]
    assert pooled.n == 12 and pd.isna(pooled.auc_week1) and pd.isna(pooled.auc_week3)
    assert pd.notna(pooled.auc_week2) and pd.notna(pooled.rps)
    forest = workflow.train_day_level_bundle(
        **args,
        settings={"trees": 10, "years_per_fold": 2},
        cpus=2,
        memory_budget_bytes=2_000_000_000,
    )
    daily = Path(forest["output_dir"])
    check_counts(next(daily.glob("day_level_summary_models*.csv")), "blended_forest")
    live = pd.DataFrame(synthetic_cases([2022], [0, -1]))
    live["true_onset_date"] = pd.NaT
    live.to_pickle(root / "live.pkl")
    scores = workflow.apply_blend_coefs_bundle.local(
        None,
        (weekly / workflow.FINAL_COEF_FILENAME).read_bytes(),
        MODELS,
        YEARS[:-1],
        YEARS[:-1],
        2022,
        combined_wide_path=str(root / "live.pkl"),
        forest_pkl=(daily / workflow.FOREST_MODEL_FILENAME).read_bytes(),
    )
    for csv in (scores.weekly_csv, scores.daily_csv):
        assert csv
        dates = pd.read_csv(io.BytesIO(csv))["time"]
        assert set(pd.to_datetime(dates).dt.strftime("%m-%d")) == {"08-01", "10-31"}


if __name__ == "__main__":
    sys.path.insert(0, "src/ai_almanac/envs")
    import blend_entrypoint

    workflow = blend_entrypoint._load_workflow()
    sys.path.insert(0, str(workflow.BLENDING_ROOT))
    check_onsets(workflow)
    check_training(workflow, Path(sys.argv[1]))
