from datetime import date
from unittest.mock import Mock

import numpy as np
import pytest
import xarray as xr
from ai_almanac_tools import benchmark_observations as observations
from ai_almanac_tools.sources import era5_arco


def test_era5_windows_and_yearly_rainfall(tmp_path, monkeypatch):
    coverage = Mock()
    windows = []

    def months(hourly, start, end, folder, *, name, **kwargs):
        windows.append((start, end))
        paths = []
        for index, days in enumerate([["04-30", "05-01"], ["05-01", "05-02"]]):
            path = folder / f"chunk-{index}.nc"
            xr.DataArray(
                np.ones((2, 1, 1)),
                dims=("valid_time", "latitude", "longitude"),
                coords={
                    "valid_time": np.array(
                        [f"{start.year}-{day}" for day in days], dtype="datetime64[D]"
                    ),
                    "latitude": [5.0],
                    "longitude": [38.0],
                },
                name=name,
            ).to_netcdf(path)
            paths.append(path)
        return {start.year: paths}

    monkeypatch.setattr(era5_arco, "open_hourly", Mock(return_value="hourly"))
    monkeypatch.setattr(era5_arco, "require_coverage", coverage)
    monkeypatch.setattr(era5_arco, "write_daily_months", months)
    observations.fetch_remote_obs(
        {"provider": "era5_arco"},
        {
            "start_year_clim": 2019,
            "start_date": "2020-05-01",
            "end_date": "2020-07-31",
            "fallback_date": "04-30",
        },
        tmp_path,
    )
    coverage.assert_called_once_with("hourly", date(2019, 4, 30), date(2020, 9, 16))
    assert windows == [(date(year, 4, 30), date(year, 9, 16)) for year in (2019, 2020)]
    for year in (2019, 2020):
        with xr.open_dataset(tmp_path / f"{year}.nc") as ds:
            assert ds.RAINFALL.dims == ("TIME", "LATITUDE", "LONGITUDE")
            assert ds.RAINFALL.attrs["units"] == "mm/day"
            assert ds.sizes["TIME"] == 3
            assert ds.indexes["TIME"].is_unique


def test_incomplete_observations_are_rejected():
    with pytest.raises(ValueError, match="missing required dimensions.*lon"):
        observations._canonicalize_data_array(
            xr.DataArray([[1]], dims=("valid_time", "lat")), "rain"
        )
