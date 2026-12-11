from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ai_almanac.server.services import job_workload
from ai_almanac.server.services.romp import (
    model_file_names,
    model_file_pattern,
    render_romp_config,
    romp_safe_model_name,
)


def _job_config() -> dict:
    return {
        "model_name": "fuxi",
        "obs_dir": "/data/observations with spaces",
        "model_dir": "/data/fuxi",
        "romp_region": "Ethiopia",
        "dataset_config": {
            "source_name": "CHIRPS Ethiopia",
            "obs_file_pattern": "{}.nc",
            "obs_var": "RAINFALL",
        },
        "model_config": {
            "file_pattern": "{}.nc",
            "model_var": "tp",
            "unit_cvt": 1000,
            "start_date": "1998-01-01",
            "end_date": "2024-12-31",
        },
        "romp_params": {
            "region": "Ethiopia",
            "start_date": "1998-01-01",
            "end_date": "2024-12-31",
            "start_year_clim": 1998,
            "end_year_clim": 2024,
            "max_forecast_day": 30,
            "init_days": "2,5",
            "wet_threshold": 25,
            "parallel": True,
        },
    }


def test_render_romp_config_propagates_job_inputs() -> None:
    rendered = render_romp_config(
        _job_config(),
        Path("/tmp/job/output"),
        Path("/tmp/job/figure"),
    )
    namespace: dict = {}

    exec(rendered, {}, namespace)

    assert namespace["obs_dir"] == "/data/observations with spaces"
    assert namespace["model_dir_list"] == ("/data/fuxi",)
    assert namespace["model_list"] == ("fuxi",)
    assert namespace["unit_cvt_list"] == (1000,)
    assert namespace["start_date"] == (1998, 1, 1)
    assert namespace["end_date"] == (2024, 12, 31)
    assert namespace["init_days"] == (2, 5)
    assert namespace["wet_threshold"] == 25
    assert namespace["plot_spatial_far_mr_mae"] is False


@pytest.mark.parametrize(
    ("display_name", "safe"),
    [
        # ROMP rejects model names with spaces.
        ("AIFS Single v2", "AIFS_Single_v2"),
        ("AIFS   Ensemble\tv2", "AIFS_Ensemble_v2"),
        ("  fuxi  ", "fuxi"),
        ("graphcast", "graphcast"),
        ("GraphCast (v2.1)", "GraphCast_v2.1"),
        # The name is written into an exec'd config, so nothing else survives.
        ('fuxi",)\n__import__("os")#', "fuxi___import___os"),
        ("()", "model"),
    ],
)
def test_romp_safe_model_name_keeps_only_name_characters(display_name: str, safe: str) -> None:
    assert romp_safe_model_name(display_name) == safe


class _Process:
    def __init__(self, exit_code: int = 0) -> None:
        self.stdout = iter(["workload output\n"])
        self.args = ["pixi", "run"]
        self._exit_code = exit_code

    def wait(self) -> int:
        return self._exit_code


def _local_storage(output_dir: Path, figure_dir: Path):
    class Storage:
        is_local = True

        def job_output_uri(self, job_id: str) -> tuple[str, str]:
            output_dir.mkdir(parents=True, exist_ok=True)
            figure_dir.mkdir(parents=True, exist_ok=True)
            return str(output_dir), str(figure_dir)

    return Storage()


def test_benchmark_workload_hands_romp_a_config_of_the_job_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_dir = tmp_path / "job" / "output"
    commands: list[list[str]] = []

    def fake_pixi_run(command: list[str], env=None) -> _Process:
        commands.append(command)
        return _Process()

    monkeypatch.setattr(
        job_workload, "get_storage", lambda: _local_storage(output_dir, tmp_path / "job" / "fig")
    )
    monkeypatch.setattr(job_workload, "pixi_run", fake_pixi_run)

    job_workload._run_pixi("job-1", _job_config())

    (command,) = commands
    config_path = next(Path(arg) for arg in command if arg.endswith(".in"))
    namespace: dict = {}
    exec(config_path.read_text(), {}, namespace)
    assert namespace["model_list"] == ("fuxi",)
    assert namespace["obs_dir"] == "/data/observations with spaces"


@pytest.mark.parametrize("workload", ["benchmark", "blend"])
def test_a_workload_that_exits_nonzero_fails_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workload: str
) -> None:
    def failing_run(command: list[str], env=None) -> _Process:
        return _Process(exit_code=2)

    monkeypatch.setattr(
        job_workload, "get_storage", lambda: _local_storage(tmp_path / "out", tmp_path / "fig")
    )
    monkeypatch.setattr(job_workload, "pixi_run", failing_run)
    monkeypatch.setattr(job_workload, "blending_pixi_run", failing_run)
    monkeypatch.setattr(job_workload, "blending_env_dir", lambda: tmp_path / "blend-env")

    with pytest.raises(subprocess.CalledProcessError):
        if workload == "benchmark":
            job_workload._run_pixi("job-1", _job_config())
        else:
            job_workload._run_blend("job-1", {"job_type": "blend", "model_names": ["aifs"]})


def test_blend_workload_runs_in_the_managed_blending_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_dir = tmp_path / "job" / "output"
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_blending_run(command: list[str], env=None) -> _Process:
        calls.append((command, env))
        return _Process()

    monkeypatch.setattr(
        job_workload, "get_storage", lambda: _local_storage(output_dir, tmp_path / "job" / "fig")
    )
    monkeypatch.setattr(job_workload, "blending_pixi_run", fake_blending_run)
    monkeypatch.setattr(job_workload, "blending_env_dir", lambda: tmp_path / "blend-env")

    job_workload._run_blend("job-1", {"job_type": "blend", "model_names": ["aifs"]})

    ((command, env),) = calls
    config_path = Path(command[command.index("--config") + 1])
    assert json.loads(config_path.read_text())["model_names"] == ["aifs"]
    assert command[command.index("--output-dir") + 1] == str(output_dir)
    assert env["ALMANAC_BLENDING_ROOT"] == str(tmp_path / "blend-env" / "onset-blending")


@pytest.mark.parametrize(
    ("year_lists", "expected"),
    [
        (
            {"years": [2012, 2014], "years_clim": [2010, 2011, 2012, 2014]},
            ((2012, 2014), (2010, 2011, 2012, 2014)),
        ),
        # Without lists ROMP evaluates the full date range.
        ({}, (None, None)),
    ],
)
def test_render_romp_config_evaluates_only_the_listed_years(
    year_lists: dict, expected: tuple
) -> None:
    config = _job_config()
    config["romp_params"] = {**config["romp_params"], **year_lists}
    namespace: dict = {}

    exec(render_romp_config(config, Path("/tmp/out"), Path("/tmp/fig")), {}, namespace)

    assert (namespace["years"], namespace["years_clim"]) == expected


def test_render_romp_config_names_the_model_files_dims_for_romp() -> None:
    config = _job_config()
    config["model_config"] = {
        **config["model_config"],
        "forecast_dims": {"init_time": "time", "step": "prediction_timedelta_daily"},
    }
    namespace: dict = {}

    exec(render_romp_config(config, Path("/tmp/out"), Path("/tmp/fig")), {}, namespace)

    assert namespace["model_dims_list"] == (
        {"init_time": "time", "step": "prediction_timedelta_daily"},
    )


def test_render_romp_config_defaults_to_legacy_onset_rule() -> None:
    namespace: dict = {}
    exec(render_romp_config(_job_config(), Path("/o"), Path("/f")), {}, namespace)

    assert namespace["onset_rule"] == "legacy"
    assert namespace["onset_rule_params"] is None


def test_render_romp_config_passes_the_chosen_onset_rule() -> None:
    config = _job_config()
    config["romp_params"] |= {"onset_rule": "two_stage", "onset_rule_params": {"stage1_mm": 15}}
    namespace: dict = {}
    exec(render_romp_config(config, Path("/o"), Path("/f")), {}, namespace)

    assert namespace["onset_rule"] == "two_stage"
    assert namespace["onset_rule_params"] == {"stage1_mm": 15}


def test_render_romp_config_rejects_dim_names_that_are_not_plain_names() -> None:
    from pydantic import ValidationError

    config = _job_config()
    config["model_config"] = {
        **config["model_config"],
        "forecast_dims": {"init_time": "time'); __import__('os').system('true"},
    }

    with pytest.raises(ValidationError):
        render_romp_config(config, Path("/tmp/out"), Path("/tmp/fig"))


@pytest.mark.parametrize(
    ("config", "pattern"),
    [
        ({}, "{}.nc"),
        ({"model_config": {"file_pattern": "m_{}.nc"}}, "m_{}.nc"),
        (
            {
                "romp_params": {"file_pattern": "run_{}.nc"},
                "model_config": {"file_pattern": "m_{}.nc"},
            },
            "run_{}.nc",
        ),
    ],
    ids=["default", "registered", "run-setting-first"],
)
def test_model_files_are_opened_by_the_runs_pattern_then_the_registered_one(
    config: dict, pattern: str
) -> None:
    assert model_file_pattern(config) == pattern


@pytest.mark.parametrize(
    ("config", "names"),
    [
        (
            {"romp_params": {"start_date": "2005-05-01", "end_date": "2006-07-31"}},
            {"2005.nc", "2006.nc"},
        ),
        (
            {"model_config": {"start_date": "2005-05-01", "end_date": "2005-07-31"}},
            {"2005.nc"},
        ),
        ({}, None),
    ],
    ids=["run-dates", "registered-dates", "no-dates"],
)
def test_a_run_scores_one_model_file_per_year_of_its_dates(
    config: dict, names: set[str] | None
) -> None:
    assert model_file_names(config) == names


@pytest.mark.parametrize(
    ("max_day", "expected_windows", "expected_tolerances", "expected_bin_count", "last_bin"),
    [
        (30, ((1, 15), (16, 30)), (3, 5), 6, (26, 30)),
        (45, ((1, 15), (16, 30), (31, 45)), (3, 5, 5), 9, (41, 45)),
        (15, ((1, 15),), (3,), 3, (11, 15)),
        (20, ((1, 15), (16, 20)), (3, 5), 4, (16, 20)),
        (31, ((1, 15), (16, 31)), (3, 5), 6, (26, 31)),
    ],
)
def test_default_lead_schedule_partitions_windows_tolerances_and_bins(
    max_day: int,
    expected_windows: tuple[tuple[int, int], ...],
    expected_tolerances: tuple[int, ...],
    expected_bin_count: int,
    last_bin: tuple[int, int],
) -> None:
    from ai_almanac.server.services.romp import default_lead_schedule

    windows, tolerances, bins = default_lead_schedule(max_day)

    assert windows == expected_windows
    assert tolerances == expected_tolerances
    assert len(bins) == expected_bin_count
    assert bins[0] == (1, 5)
    assert bins[-1] == last_bin


def test_default_lead_schedule_rejects_short_horizon() -> None:
    from ai_almanac.server.services.romp import default_lead_schedule

    with pytest.raises(ValueError, match="at least 15"):
        default_lead_schedule(14)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "All"),
        ("All", "All"),
        ("all", "All"),
        (11, 11),
        ("11", 11),
        (" 51 ", 51),
        ("0,1,2", (0, 1, 2)),
        ("0, 2, 4", (0, 2, 4)),
        ([0, 1], (0, 1)),
    ],
)
def test_members_accepts_all_count_or_indices(raw, expected) -> None:
    from ai_almanac.server.services.romp import _members

    assert _members(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [0, 1, -2, "0", "1", "0,", [0], True, False, "bad", "0,0", "0, 1, 0", (1, 1), [2, 2], [0, 1.5]],
)
def test_members_rejects_fewer_than_two_members_or_invalid(bad) -> None:
    from pydantic import ValidationError

    from ai_almanac.server.services.romp import _members

    with pytest.raises(ValidationError):
        _members(bad)


def test_render_romp_config_renders_extended_schedule_ref_model_and_new_fields() -> None:
    config = _job_config()
    config["ref_model"] = "ECMWF_ENS"
    config["ref_model_dir"] = "/data/ecmwf"
    config["ref_model_config"] = {
        "model_var": "pr",
        "file_pattern": "ecmwf_{}.nc",
        "unit_cvt": 86400.0,
        "forecast_dims": {"init_time": "time", "step": "lead_time", "member": "number"},
    }
    config["romp_params"] |= {
        "max_forecast_day": 45,
        "onset_percentage_threshold": 0.6,
        "mok": "05-15",
        "fallback_date": "04-01",
        "thresh_var": "wet_thresh",
        "members": 11,
        "probabilistic": True,
    }
    namespace: dict = {}

    exec(render_romp_config(config, Path("/tmp/out"), Path("/tmp/fig")), {}, namespace)

    assert namespace["verification_window_list"] == ((1, 15), (16, 30), (31, 45))
    assert namespace["tolerance_days_list"] == (3, 5, 5)
    assert len(namespace["day_bins"]) == 9
    assert namespace["day_bins"][-1] == (41, 45)
    assert namespace["onset_percentage_threshold"] == 0.6
    assert namespace["mok"] == (5, 15)
    assert namespace["fallback_date"] == (4, 1)
    assert namespace["thresh_var"] == "wet_thresh"
    assert namespace["members"] == 11
    assert namespace["ref_model"] == "ECMWF_ENS"
    assert namespace["ref_model_dir"] == "/data/ecmwf"
    assert namespace["ref_model_var"] == "pr"
    assert namespace["ref_model_file_pattern"] == "ecmwf_{}.nc"
    assert namespace["ref_model_unit_cvt"] == 86400.0
    assert namespace["ref_model_dims"] == {
        "init_time": "time",
        "step": "lead_time",
        "member": "number",
    }
    assert namespace["plot_portrait"] is False
    assert namespace["save_fig"] is False


def test_render_romp_config_sets_ref_model_dims_none_without_ref_config() -> None:
    namespace: dict = {}
    exec(render_romp_config(_job_config(), Path("/tmp/out"), Path("/tmp/fig")), {}, namespace)
    assert namespace["ref_model_dims"] is None


def test_render_romp_config_rejects_unsafe_ref_model_dims() -> None:
    from pydantic import ValidationError

    config = _job_config()
    config["ref_model_config"] = {
        "forecast_dims": {"init_time": "time'); __import__('os').system('true"}
    }

    with pytest.raises(ValidationError):
        render_romp_config(config, Path("/tmp/out"), Path("/tmp/fig"))


def test_render_romp_config_handles_max_forecast_day_under_15_matching_modal() -> None:
    base = {
        "job_id": "short-horizon",
        "obs_dir": "/data/obs",
        "model_dir": "/data/model",
        "model_name": "aifs",
        "romp_params": {
            "start_date": "2019-05-01",
            "end_date": "2020-07-31",
            "max_forecast_day": 10,
        },
    }
    ns_default: dict = {}
    exec(render_romp_config(base, Path("/tmp/out"), Path("/tmp/fig")), {}, ns_default)
    assert ns_default["verification_window_list"] == ((1, 15), (16, 30))
    assert ns_default["tolerance_days_list"] == (3, 5)

    explicit = {
        **base,
        "romp_params": {
            **base["romp_params"],
            "verification_window_list": [[1, 5], [6, 10]],
            "day_bins": [[1, 5], [6, 10]],
        },
    }
    ns_explicit: dict = {}
    exec(render_romp_config(explicit, Path("/tmp/out"), Path("/tmp/fig")), {}, ns_explicit)
    assert ns_explicit["verification_window_list"] == ((1, 5), (6, 10))
    assert ns_explicit["tolerance_days_list"] == (3, 5)
    assert ns_explicit["day_bins"] == ((1, 5), (6, 10))
