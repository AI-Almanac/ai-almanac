"""Reading a raw forecast's season files: model names and lead-week totals."""

from __future__ import annotations

import numpy as np
import xarray as xr
from ai_almanac_tools.maps.rainfall import weekly_totals

from ai_almanac.server.services.season_rainfall import season_model_id


def _daily(lead_days: int = 45) -> xr.DataArray:
    """Day d rains d mm."""
    days = np.arange(lead_days + 1)
    return xr.DataArray(days.astype(float), coords={"day": days}, dims=("day",))


def test_season_files_are_named_by_model() -> None:
    assert season_model_id("fuxi_season_forecast.nc") == "fuxi"
    assert season_model_id("blended_forecast_probabilities.csv") is None
    assert season_model_id("_season_forecast.nc") is None


def test_lead_weeks_start_the_day_after_issue() -> None:
    assert weekly_totals(_daily()).values.tolist() == [28.0, 77.0, 126.0, 175.0]


def test_a_week_the_rollout_does_not_fully_reach_has_no_total() -> None:
    totals = weekly_totals(_daily(lead_days=10)).values

    assert totals[0] == 28.0
    assert np.isnan(totals[1:]).all()
