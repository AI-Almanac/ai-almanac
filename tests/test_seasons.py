from __future__ import annotations

from datetime import date

import pytest
from pydantic import TypeAdapter, ValidationError

from ai_almanac.server.services.seasons import (
    SeasonWindow,
    StorableSeason,
    blend_season_window,
    resolve_season,
)

KIREMT = SeasonWindow(name="Kiremt")
WINTER = SeasonWindow(name="Winter", starts="12-01", ends="02-28")


def test_in_april_the_season_is_upcoming_and_refused_with_its_first_issue_date():
    state = resolve_season(KIREMT, date(2026, 4, 15))

    assert state.phase == "upcoming"
    assert state.year == 2026
    assert state.days_until_start == 16
    assert state.refusal == (
        "Kiremt 2026 has not started: the first issue date is 1 May 2026, 16 days away."
    )


def test_in_june_the_season_is_under_way_through_today():
    state = resolve_season(KIREMT, date(2026, 6, 10))

    assert state.phase == "in_season"
    assert state.issued_through == date(2026, 6, 10)
    assert state.last_issue_date == date(2026, 7, 31)
    assert state.refusal is None


def test_in_november_the_season_has_ended_and_names_the_next_start():
    state = resolve_season(KIREMT, date(2026, 11, 5))

    assert state.phase == "ended"
    assert state.next_season_start == date(2027, 5, 1)
    assert state.summary == (
        "Kiremt 2026 ended on 31 July 2026; the next season starts on 1 May 2027."
    )
    assert "choose Kiremt 2026 as the season" in state.refusal


def test_an_ended_season_asked_for_by_year_is_a_re_forecast():
    state = resolve_season(KIREMT, date(2026, 11, 5), year=2024)

    assert state.phase == "ended"
    assert state.re_forecast is True
    assert state.issued_through == date(2024, 7, 31)
    assert state.summary.startswith("Re-forecast of Kiremt 2024")
    assert state.refusal is None


def test_a_future_year_asked_for_is_upcoming():
    assert resolve_season(KIREMT, date(2026, 11, 5), year=2027).phase == "upcoming"


def test_a_season_that_ends_before_it_starts_runs_into_the_next_year():
    assert WINTER.crosses_new_year
    assert WINTER.issue_dates_in(2026) == (date(2026, 12, 1), date(2027, 2, 28))
    assert WINTER.label(2026) == "Winter 2026–27"
    assert KIREMT.label(2026) == "Kiremt 2026"


def test_in_january_the_winter_under_way_is_the_one_that_started_last_year():
    state = resolve_season(WINTER, date(2027, 1, 15))

    assert (state.phase, state.year) == ("in_season", 2026)
    assert state.summary.startswith("Winter 2026–27 is under way")


def test_after_the_winter_ends_the_next_one_is_upcoming():
    state = resolve_season(WINTER, date(2027, 3, 10))

    assert (state.phase, state.year) == ("upcoming", 2027)
    assert state.first_issue_date == date(2027, 12, 1)


def test_a_season_that_ends_the_day_it_starts_is_refused():
    with pytest.raises(ValidationError, match="ends on the day it starts"):
        SeasonWindow(starts="05-01", ends="05-01")


def test_a_season_stored_with_onset_names_reads_as_its_start_and_end():
    stored = {
        "name": "Kiremt",
        "onset_search_start": "05-15",
        "reference_onset": "06-01",
        "last_issue_date": "08-31",
    }

    assert SeasonWindow.model_validate(stored) == SeasonWindow(
        name="Kiremt", starts="05-15", ends="08-31"
    )


def test_a_season_is_stored_in_the_shape_the_previous_release_reads():
    stored = SeasonWindow(name="Kiremt", starts="05-15", ends="08-31").stored()

    assert stored == {
        "name": "Kiremt",
        "onset_search_start": "05-15",
        "reference_onset": "06-01",
        "last_issue_date": "08-31",
    }
    assert SeasonWindow.model_validate(stored).stored() == stored


def test_a_season_that_runs_into_the_next_year_cannot_be_stored_yet():
    storable = TypeAdapter(StorableSeason)

    assert storable.validate_python(KIREMT.model_dump()) == KIREMT
    with pytest.raises(ValidationError, match="runs into the next year is not supported yet"):
        storable.validate_python(WINTER.model_dump())


def test_a_blend_forecast_starts_on_the_onset_search_start_the_blend_was_trained_on():
    window = blend_season_window(
        {"cutoff_month_day": "05-15", "ref_onset_month_day": "06-10"},
        SeasonWindow(name="Kiremt", starts="04-01", ends="08-15"),
    )

    assert window == SeasonWindow(name="Kiremt", starts="05-15", ends="08-15")


def test_a_blend_with_no_season_given_runs_over_its_own_dates():
    window = blend_season_window({"issue_end_month_day": "08-31"}, None)

    assert (window.starts, window.ends) == ("05-01", "08-31")


def test_a_blend_season_that_would_run_into_the_next_year_is_refused():
    with pytest.raises(ValueError, match="scores one calendar year at a time"):
        blend_season_window({"cutoff_month_day": "08-01"}, None)


def test_a_stored_reference_onset_is_never_before_the_start():
    late = SeasonWindow(name="Late", starts="07-01", ends="09-30")

    assert late.stored()["reference_onset"] == "07-01"
    assert late.stored("06-15")["reference_onset"] == "07-01"
    assert KIREMT.stored("06-15")["reference_onset"] == "06-15"


def test_a_season_that_runs_into_the_next_year_is_stored_by_its_start_and_end():
    assert WINTER.stored() == {"name": "Winter", "starts": "12-01", "ends": "02-28"}


def test_a_season_given_both_namings_at_once_is_refused():
    with pytest.raises(ValidationError, match="onset_search_start"):
        SeasonWindow.model_validate(
            {"name": "Kiremt", "starts": "05-01", "ends": "07-31", "onset_search_start": "06-01"}
        )
