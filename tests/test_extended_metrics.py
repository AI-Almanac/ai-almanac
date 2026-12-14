import numpy as np
import pytest
import xarray as xr

from ai_almanac.server.services.extended_metrics import spatial_metrics


def _field(values) -> xr.DataArray:
    values = np.asarray(values, dtype=float)
    return xr.DataArray(
        values.reshape(len(values), 1, 1),
        dims=("time", "lat", "lon"),
        coords={
            "time": np.arange(len(values)).astype("datetime64[D]"),
            "lat": [10.0],
            "lon": [40.0],
        },
    )


def _cell(metrics: xr.Dataset) -> dict[str, float]:
    return {name: float(metrics[name].values.item()) for name in metrics.data_vars}


def test_a_perfect_forecast_has_no_error_and_full_correlation() -> None:
    rain = _field([0.0, 3.0, 1.0, 7.0])

    cell = _cell(spatial_metrics(rain, rain))

    assert cell == pytest.approx({"rmse": 0.0, "mae": 0.0, "bias": 0.0, "acc": 1.0})


def test_a_constant_wet_offset_shows_as_bias_without_hurting_correlation() -> None:
    obs = _field([0.0, 3.0, 1.0, 7.0])

    cell = _cell(spatial_metrics(obs + 2.0, obs))

    assert cell == pytest.approx({"rmse": 2.0, "mae": 2.0, "bias": 2.0, "acc": 1.0})


def test_a_forecast_that_rains_on_the_dry_days_is_anticorrelated() -> None:
    cell = _cell(spatial_metrics(_field([5.0, 0.0, 5.0, 0.0]), _field([0.0, 5.0, 0.0, 5.0])))

    assert cell["acc"] == pytest.approx(-1.0)


def test_days_missing_from_either_field_are_left_out_of_every_metric() -> None:
    obs = _field([0.0, np.nan, 1.0, 7.0])
    model = _field([1.0, 100.0, 2.0, 8.0])

    cell = _cell(spatial_metrics(model, obs))

    assert cell == pytest.approx({"rmse": 1.0, "mae": 1.0, "bias": 1.0, "acc": 1.0})


def test_correlation_is_undefined_for_a_forecast_that_never_varies() -> None:
    cell = _cell(spatial_metrics(_field([2.0, 2.0, 2.0]), _field([0.0, 3.0, 1.0])))

    assert np.isnan(cell["acc"])
