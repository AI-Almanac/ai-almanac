"""Synthetic ROMP-shaped outputs for the stub runner.

Used when `RUNNER_MODE != 'pixi'` to produce valid-shaped NetCDF metrics and
placeholder figures so the full UI flow (submit → status → metrics map →
figures) works end-to-end without the benchmark environment installed. The
output schema matches what ROMP itself produces, so downstream metrics/map/
figure code does not distinguish stub from real.

That includes ROMP's split between its two output paths: a deterministic run
emits spatial NetCDF metrics and no skill scores, a probabilistic run emits
skill-score CSVs and no NetCDF. The two are mutually exclusive because
`spatial_far_mr_mae_map` and `skill_score_in_bins` each early-return on the
other's mode (momp/app/spatial_far_mr_mae.py:33, momp/app/bin_skill_score.py:38).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

# The verification windows ROMP emits, matching the hardcoded
# verification_window_list in services/romp.py so the window picker and the
# skill-score lead axis see the same values the real runner produces.
WINDOWS = ("1-15", "16-30")

# The day bins ROMP scores within each verification window
# (romp.py day_bins, filtered to the window by momp/lib/control.py).
BINS_BY_WINDOW: dict[str, tuple[tuple[int, int], ...]] = {
    "1-15": ((1, 5), (6, 10), (11, 15)),
    "16-30": ((16, 20), (21, 25), (26, 30)),
}

_OVERALL_HEADER = (
    "Fair_Brier_Score,Fair_Brier_Score_Climatology,Fair_Brier_Skill_Score,"
    "Fair_RPS,Fair_RPS_Climatology,Fair_RPS_Skill_Score,AUC,AUC_ref"
)
_BINNED_HEADER = (
    "Bin,clean_bins,Fair_Brier_Skill_Score,AUC,AUC_ref,"
    "Fair_Brier_Score_Forecast,Fair_Brier_Score_Climatology"
)
_RELIABILITY_HEADER = (
    "Bin_Range,Bin_Lower,Bin_Upper,N_Forecasts,Mean_Forecast_Prob,"
    "Observed_Frequency,Frequency,Error_Bar"
)


def resolve_grid(config: dict) -> tuple[list[float], list[float]]:
    """Match the input obs grid when possible; otherwise a 10x10 stub grid."""
    import numpy as np

    obs_dir = config.get("obs_dir")
    if obs_dir:
        try:
            from glob import glob

            ncs = sorted(glob(str(Path(obs_dir) / "*.nc")))
            if ncs:
                import xarray as xr

                with xr.open_dataset(ncs[0]) as ds:
                    for lat_name in ("lat", "latitude", "LAT", "LATITUDE"):
                        if lat_name in ds.coords or lat_name in ds.dims:
                            lat_vals = ds[lat_name].values.tolist()
                            break
                    else:
                        lat_vals = list(np.linspace(-10, 10, 10))
                    for lon_name in ("lon", "longitude", "LON", "LONGITUDE"):
                        if lon_name in ds.coords or lon_name in ds.dims:
                            lon_vals = ds[lon_name].values.tolist()
                            break
                    else:
                        lon_vals = list(np.linspace(30, 50, 10))
                    return lat_vals, lon_vals
        except Exception:
            pass
    return (
        list(np.linspace(-10, 10, 10)),
        list(np.linspace(30, 50, 10)),
    )


def _stub_provenance(config: dict | None = None) -> dict:
    params = (config or {}).get("romp_params") or {}
    return {
        "onset_rule": params.get("onset_rule") or "legacy",
        "onset_rule_params": params.get("onset_rule_params") or {},
        "onset_rule_fingerprint": "stub000000",
        "momp_version": "stub",
        "onset_percentage_threshold": float(
            params.get("onset_percentage_threshold")
            if params.get("onset_percentage_threshold") is not None
            else 0.5
        ),
    }


def write_metric_nc(
    out_path: Path,
    lat: list[float],
    lon: list[float],
    model_name: str,
    window: str,
    config: dict | None = None,
) -> None:
    import numpy as np
    import xarray as xr

    out_path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(hash((model_name, window)) & 0xFFFFFFFF)
    shape = (len(lat), len(lon))

    # Plausible bounded values per metric so the map renders meaningfully.
    values = {
        "false_alarm_rate": rng.uniform(0.0, 0.6, size=shape),
        "miss_rate": rng.uniform(0.0, 0.5, size=shape),
        "mae": rng.uniform(0.5, 5.0, size=shape),
        "rmse": rng.uniform(0.5, 6.0, size=shape),
        "bias": rng.uniform(-2.0, 2.0, size=shape),
    }
    prov = _stub_provenance(config)
    ds = xr.Dataset(
        {name: (("lat", "lon"), arr) for name, arr in values.items()},
        coords={"lat": lat, "lon": lon},
        attrs={
            "model": model_name,
            "verification_window": window,
            "source": "ai-almanac stub runner — synthetic values, not real metrics",
            "onset_rule": prov["onset_rule"],
            "onset_rule_params": json.dumps(prov["onset_rule_params"]),
            "onset_rule_fingerprint": prov["onset_rule_fingerprint"],
            "momp_version": prov["momp_version"],
            "onset_percentage_threshold": prov["onset_percentage_threshold"],
        },
    )
    ds.to_netcdf(out_path)


def write_climatology_onset_nc(
    output_dir: Path,
    lat: list[float],
    lon: list[float],
    years_label: str = "1998-2024",
) -> Path:
    import numpy as np
    import xarray as xr

    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(hash(("climatology_onset_doy", years_label)) & 0xFFFFFFFF)
    arr = rng.uniform(135.0, 185.0, size=(len(lat), len(lon)))
    da = xr.DataArray(
        arr,
        dims=("lat", "lon"),
        coords={"lat": lat, "lon": lon},
        name="climatology_onset_doy",
        attrs={"units": "day_of_year", "years": years_label},
    )
    out_path = output_dir / f"climatology_onset_doy_{years_label}.nc"
    da.to_netcdf(out_path)
    return out_path


def write_run_metadata(
    output_dir: Path,
    model_name: str,
    config: dict | None = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"run_metadata_{model_name}.json"
    path.write_text(json.dumps(_stub_provenance(config), indent=2) + "\n")
    return path


def write_skill_score_csvs(
    output_dir: Path,
    model_name: str,
    window: str,
) -> list[Path]:
    """Write the pair of skill-score CSVs a probabilistic ROMP run produces.

    Column names and order match momp/io/output.py:save_score_results exactly;
    the parser in services/skill_scores.py is keyed off them.
    """
    import numpy as np

    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(hash((model_name, window, "skill")) & 0xFFFFFFFF)

    def fmt(value: float) -> str:
        return f"{value:.4f}"

    # Skill decays with lead time, so later bins score worse — otherwise the
    # curves are flat noise and tell you nothing about whether the chart works.
    bins = BINS_BY_WINDOW.get(window, ((1, 5),))
    binned_rows = []
    for index, (start, end) in enumerate(bins):
        decay = index / max(len(bins), 1)
        bss = float(rng.uniform(0.05, 0.35) - decay * 0.4)
        auc = float(rng.uniform(0.72, 0.90) - decay * 0.15)
        bs_fcst = float(rng.uniform(0.06, 0.14) + decay * 0.05)
        binned_rows.append(
            ",".join(
                [
                    f"Days {start}-{end}",
                    f"{start}-{end}",
                    fmt(bss),
                    fmt(auc),
                    fmt(float(rng.uniform(0.48, 0.54))),
                    fmt(bs_fcst),
                    fmt(float(rng.uniform(0.12, 0.18))),
                ]
            )
        )

    binned_path = output_dir / f"binned_skill_scores_{model_name}_{window}.csv"
    binned_path.write_text(_BINNED_HEADER + "\n" + "\n".join(binned_rows) + "\n")

    overall_path = output_dir / f"overall_skill_scores_{model_name}_{window}.csv"
    overall_bs = float(rng.uniform(0.08, 0.14))
    overall_bs_clim = float(rng.uniform(0.14, 0.20))
    overall_rps = float(rng.uniform(0.06, 0.11))
    overall_rps_clim = float(rng.uniform(0.11, 0.16))
    overall_path.write_text(
        _OVERALL_HEADER
        + "\n"
        + ",".join(
            [
                fmt(overall_bs),
                fmt(overall_bs_clim),
                fmt(float(rng.uniform(0.05, 0.30))),
                fmt(overall_rps),
                fmt(overall_rps_clim),
                fmt(float(rng.uniform(0.05, 0.25))),
                fmt(float(rng.uniform(0.74, 0.88))),
                fmt(float(rng.uniform(0.48, 0.54))),
            ]
        )
        + "\n"
    )

    counts = [int(rng.integers(15, 180)) for _ in range(10)]
    total = sum(counts)
    reliability_rows = []
    for i, n_fcst in enumerate(counts):
        low = i / 10.0
        high = (i + 1) / 10.0
        mean_p = float(np.clip((low + high) / 2.0 + rng.uniform(-0.02, 0.02), low, high))
        obs_f = float(np.clip(mean_p + rng.uniform(-0.06, 0.06), 0.0, 1.0))
        freq = n_fcst / total
        err = math.sqrt(obs_f * (1.0 - obs_f) / n_fcst)
        reliability_rows.append(
            ",".join(
                [
                    f"{low:.1f}-{high:.1f}",
                    f"{low:.1f}",
                    f"{high:.1f}",
                    str(n_fcst),
                    f"{mean_p:.3f}",
                    f"{obs_f:.3f}",
                    f"{freq:.3f}",
                    f"{err:.3f}",
                ]
            )
        )
    reliability_path = output_dir / f"reliability_{model_name}_{window}.csv"
    reliability_path.write_text(_RELIABILITY_HEADER + "\n" + "\n".join(reliability_rows) + "\n")

    return [overall_path, binned_path, reliability_path]


def write_placeholder_figure(path: Path, model_name: str, figure_name: str) -> None:
    """Render a tiny matplotlib image so the figure viewer has something to show."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        fig, ax = plt.subplots(figsize=(6, 4))
        ax.imshow(
            np.random.default_rng(hash(figure_name) & 0xFFFFFFFF).random((20, 30)),
            cmap="viridis",
        )
        ax.set_title(f"[STUB] {figure_name} — {model_name}")
        ax.axis("off")
        fig.tight_layout()
        fig.savefig(path, dpi=80)
        plt.close(fig)
    except Exception:
        # If matplotlib isn't installed, drop a tiny PNG so the link works.
        path.write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00"
            b"\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9c"
            b"c\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
