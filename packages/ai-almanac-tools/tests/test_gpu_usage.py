from types import SimpleNamespace

import pytest
from ai_almanac_tools import gpu_usage


def test_samples_the_highest_device_allocation_across_frameworks(monkeypatch):
    samples = iter([1024, 31000, 8096])
    monkeypatch.setattr(gpu_usage.shutil, "which", lambda _: "/bin/nvidia-smi")
    monkeypatch.setattr(
        gpu_usage.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=f"L40S, {next(samples)}, 46068"),
    )
    finished = iter([False, False, True])
    stop = SimpleNamespace(wait=lambda _delay: next(finished))
    assert gpu_usage._sample_peak(stop) == "gpu='L40S' sampled_peak_mib=31000 capacity_mib=46068"


def test_gpu_metrics_cannot_mask_a_failed_rollout(monkeypatch, capsys):
    from unittest.mock import Mock

    monkeypatch.setattr(gpu_usage.shutil, "which", lambda _: None)
    rollout = Mock(side_effect=RuntimeError("failed inference"))
    with (
        pytest.raises(RuntimeError, match="failed inference"),
        gpu_usage.measure_rollout("graphcast", 45, 2),
    ):
        rollout()
    log = capsys.readouterr().out
    assert "model=graphcast lead_days=45 dates=2" in log
    assert "success=False gpu_sample=unavailable" in log
