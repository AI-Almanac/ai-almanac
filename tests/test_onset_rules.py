from __future__ import annotations

import pytest
from pydantic import ValidationError

from ai_almanac.server.services.benchmark_domain import _onset_rule_errors
from ai_almanac.server.services.job_submission import RompParams


def test_job_params_accept_a_valid_onset_definition() -> None:
    params = RompParams(
        onset_rule="moron_robertson", onset_rule_params={"threshold": None, "wet_days": 7}
    )
    assert params.onset_rule_params == {"threshold": None, "wet_days": 7}


@pytest.mark.parametrize(
    ("rule", "params", "message"),
    [
        ("pentad", {}, "Unknown onset rule"),
        ("two_stage", {"days": 3}, "unknown parameter"),
        ("two_stage", {"stage1_days": 0}, "at least 1"),
        ("two_stage", {"stage1_days": 2.5}, "must be a int"),
        ("two_stage", {"inclusive": 1}, "must be a bool"),
        ("legacy", {"wet_spell": None}, "is required"),
        ("legacy", {"wet_threshold": 15.0}, "unknown parameter"),
        ("two_stage", {"stage1_mm": float("nan")}, "finite"),
        ("two_stage", {"stage1_mm": float("inf")}, "finite"),
        ("two_stage", {"stage1_mm": float("-inf")}, "finite"),
    ],
)
def test_job_params_reject_bad_onset_definitions(rule, params, message) -> None:
    with pytest.raises(ValidationError, match=message):
        RompParams(onset_rule=rule, onset_rule_params=params)


def test_params_without_a_rule_name_are_checked_against_legacy() -> None:
    with pytest.raises(ValidationError, match="legacy: unknown parameter"):
        RompParams(onset_rule_params={"stage1_mm": 10})


def test_benchmark_validation_reports_onset_errors_before_submission() -> None:
    assert _onset_rule_errors({}) == []
    assert _onset_rule_errors({"onset_rule_params": [1]}) == ["onset_rule_params must be an object"]
    assert _onset_rule_errors({"onset_rule": "two_stage", "onset_rule_params": {"x": 1}})


def test_a_legacy_dry_spell_at_the_value_runs_use_reads_as_unchanged() -> None:
    from ai_almanac.server.services.onset_rules import changed_params

    assert changed_params("legacy", None, {"dry_spell": 7}) == []


def test_a_legacy_dry_spell_reads_as_changed_only_when_it_differs_from_what_runs_use() -> None:
    from ai_almanac.server.services.onset_rules import changed_params

    changed = changed_params("legacy", None, {"dry_spell": 5})
    assert [change["value"] for change in changed] == [5]


@pytest.mark.parametrize(
    ("rule", "params", "settings", "expected_fragment"),
    [
        ("legacy", {"wet_spell": 3, "dry_spell": 7, "dry_extent": 5}, None, "dry_extent"),
        ("legacy", {"wet_spell": 3, "dry_spell": 0, "dry_extent": 10}, None, "dry_spell >= 1"),
        ("legacy", {}, {"wet_spell": 3, "dry_spell": 7, "dry_extent": 5}, "dry_extent"),
        ("moron_robertson", {"follow_days": 5, "dry_window": 10}, None, "follow_days"),
    ],
)
def test_onset_rule_cross_field_validation(rule, params, settings, expected_fragment) -> None:
    from ai_almanac.server.services.onset_rules import onset_rule_errors

    errors = onset_rule_errors(rule, params, settings=settings)
    assert errors
    assert any(expected_fragment in err for err in errors)


def test_onset_rule_cross_field_validation_allows_disabled_vetos() -> None:
    from ai_almanac.server.services.onset_rules import onset_rule_errors

    assert onset_rule_errors("legacy", {"wet_spell": 3, "dry_spell": 7, "dry_extent": 0}) == []
    assert onset_rule_errors("legacy", {"wet_spell": 3, "dry_spell": 7, "dry_extent": 10}) == []
    assert onset_rule_errors("moron_robertson", {"follow_days": 0, "dry_window": 10}) == []


def test_romp_params_catches_flat_legacy_cross_field_errors() -> None:
    with pytest.raises(ValidationError, match="dry_extent"):
        RompParams(wet_spell=3, dry_spell=7, dry_extent=5)
    with pytest.raises(ValidationError, match="dry_spell >= 1"):
        RompParams(wet_spell=3, dry_spell=0, dry_extent=10)


def test_onset_rules_expose_uses_threshold_metadata() -> None:
    from ai_almanac.server.services.onset_rules import onset_rules

    rules = onset_rules()
    assert rules["legacy"]["uses_threshold"] == "required"
    assert rules["moron_robertson"]["uses_threshold"] == "optional"
    assert rules["two_stage"]["uses_threshold"] == "ignored"


@pytest.mark.asyncio
async def test_config_onset_rules_and_metrics_endpoints(client) -> None:
    resp = await client.get("/config/onset-rules")
    assert resp.status_code == 200
    items = resp.json()
    by_name = {item["name"]: item for item in items}
    assert {"legacy", "moron_robertson", "two_stage"} <= set(by_name)
    assert by_name["legacy"]["is_default"] is True
    assert by_name["legacy"]["uses_threshold"] == "required"
    assert by_name["moron_robertson"]["uses_threshold"] == "optional"
    assert by_name["two_stage"]["uses_threshold"] == "ignored"
    assert by_name["legacy"]["display_name"]
    assert by_name["legacy"]["params"]
    assert by_name["legacy"]["settings"]

    metrics_resp = await client.get("/config/metrics")
    assert metrics_resp.status_code == 200
    metric_ids = {m["id"]: m for m in metrics_resp.json()}
    assert "climatology_onset_doy" in metric_ids
    assert metric_ids["climatology_onset_doy"]["unit"] == "day_of_year"
