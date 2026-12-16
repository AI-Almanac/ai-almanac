"""Billing boundaries that are easy to miss when comparing the two runners."""

from dataclasses import replace

import pytest

from scripts.estimate_job_costs import Assumptions, estimate, pilot_month, scenarios


def test_cached_season_still_pays_to_read_every_trajectory():
    *_, cold, warm = scenarios()
    a = Assumptions()
    warm_cost = estimate(warm, a)
    cold_cost = estimate(cold, a)
    assert warm_cost.aws_google == pytest.approx((5.0404 + 5.3603 + 0.4111) * 0.12)
    assert warm_cost.aws_google == cold_cost.aws_google
    assert warm_cost == estimate(warm, replace(a, gpu="p5.4xlarge", gpu_start=100))
    assert warm_cost.aws_return < cold_cost.aws_return


def test_day_level_training_reads_the_combined_table_only_on_modal():
    _, _, weekly, daily, *_ = scenarios()
    a = Assumptions()
    assert estimate(daily, a).aws_google == estimate(weekly, a).aws_google
    assert estimate(daily, a).modal_google - estimate(weekly, a).modal_google == pytest.approx(
        10.33 * 0.12
    )


def test_host_setup_is_paid_once_and_weights_once_per_chunk():
    update = next(j for j in scenarios() if j.name == "Three-model update")
    a = Assumptions(gpu_speed=2)
    cost = estimate(update, a)
    gpu_hour = 2.24208 + 500 * 0.08 / 720 + 0.005
    cpu_hour = 1.0584 + 300 * 0.08 / 720 + 0.005
    assert cost.aws_compute == pytest.approx(
        ((15 / 2 + 10 + 3 * 2) * gpu_hour + 10 * cpu_hour) / 60
    )
    assert cost.modal_compute_80 - cost.modal_compute_sized == pytest.approx(
        900 * (0.000747 - 0.000608)
    )


def test_credits_cannot_pay_the_google_bill():
    jobs = scenarios()
    a = Assumptions(aws_rate=0)
    totals = pilot_month(jobs, a).totals()
    assert totals["aws_fully_credited"] == pytest.approx(
        sum(j.read_gib * j.monthly_runs for j in jobs) * 0.12
    )
    assert totals["aws"] > totals["aws_fully_credited"] > 0
    assert totals["modal_80"] == pytest.approx(
        sum(j.monthly_runs * estimate(j, a).totals()["modal_80"] for j in jobs)
    )


def test_original_aifs_ensemble_keeps_the_large_a100():
    ensemble = next(j for j in scenarios() if j.a100_80_required)
    cost = estimate(ensemble, Assumptions())
    assert cost.modal_compute_sized == cost.modal_compute_80
