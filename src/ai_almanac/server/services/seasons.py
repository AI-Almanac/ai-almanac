"""The season a workspace works in: a named period of the year whose dates a forecast
issues on, e.g. Ethiopia's Kiremt or a December–February winter.

A season whose end comes before its start runs into the next year, and is known by
the year it starts in. Zero-padded ``MM-DD`` strings compare lexically in calendar
order, which the checks below rely on. Onset dates are not part of a season: they
belong to the blends that search for onset.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, computed_field, model_validator

from ai_almanac.settings import get_packaged_seasons

# The fallback season, for a workspace that sets none and works where no preset is
# the usual one. A blend that names no season dates was trained on the same dates
# (the blend's DEFAULT_CUTOFF_MONTH_DAY and the blending app's issue_end_month_day).
DEFAULT_SEASON_START = "05-01"
DEFAULT_SEASON_END = "07-31"
# The reference onset a blend that names none is scored against; it matches the
# blend's DEFAULT_REF_ONSET_MONTH_DAY.
DEFAULT_REFERENCE_ONSET = "06-01"

# Seasons stored before seasons were general named their dates after onset.
_STORED_NAMES = {"onset_search_start": "starts", "last_issue_date": "ends"}


def parse_month_day(value: str) -> str:
    """A zero-padded ``MM-DD`` that exists in every year; Feb 29 is refused because a
    season builds a date from it for each year."""
    try:
        datetime.strptime(f"2001-{value}", "%Y-%m-%d")
        valid = len(value) == 5
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(
            f"must be a calendar date in MM-DD form (e.g. 05-01, not Feb 29), got {value!r}"
        )
    return value


MonthDay = Annotated[str, AfterValidator(parse_month_day)]


class SeasonWindow(BaseModel):
    """A named period of the year that forecasts issue on."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = "Rainy season"
    starts: MonthDay = DEFAULT_SEASON_START
    ends: MonthDay = DEFAULT_SEASON_END

    @model_validator(mode="before")
    @classmethod
    def _from_stored_shape(cls, raw: object) -> object:
        """A season stored with onset names reads as its start and end; its reference
        onset was a blend setting, which a season no longer carries."""
        if not isinstance(raw, Mapping) or not _STORED_NAMES.keys() & raw.keys():
            return raw
        if set(_STORED_NAMES.values()) & raw.keys():
            return raw  # both namings at once: extra="forbid" refuses the onset names
        return {
            _STORED_NAMES.get(key, key): value
            for key, value in raw.items()
            if key != "reference_onset"
        }

    @model_validator(mode="after")
    def _lasts_more_than_a_day(self) -> Self:
        if self.ends == self.starts:
            raise ValueError(
                f"the season ends on the day it starts, {self.starts}; choose another end date"
            )
        return self

    @property
    def crosses_new_year(self) -> bool:
        return self.ends < self.starts

    def issue_dates_in(self, year: int) -> tuple[date, date]:
        """The first and last issue dates of the season that starts in ``year``."""
        end_year = year + 1 if self.crosses_new_year else year
        return _on(year, self.starts), _on(end_year, self.ends)

    def label(self, year: int) -> str:
        """``Kiremt 2026``, or ``Winter 2026–27`` for one that runs into the next year."""
        if not self.crosses_new_year:
            return f"{self.name} {year}"
        return f"{self.name} {year}–{(year + 1) % 100:02d}"

    def start_year_on(self, day: date) -> int:
        """The year the season ``day`` falls in started; between seasons, the year of
        ``day`` itself, whose season is the next to come or the last to end."""
        for year in (day.year - 1, day.year):
            first, last = self.issue_dates_in(year)
            if first <= day <= last:
                return year
        return day.year

    def stored(self, reference_onset: str | None = None) -> dict:
        """The season as stored. One that ends in the year it starts keeps the shape every
        release that may be rolled back to reads: onset names, with the reference onset
        that release seeds new blends from (``reference_onset``, else the blend default),
        held on or after the start as that shape requires. One that runs into the next
        year was saved by a release that reads ``starts``/``ends``, so it keeps them."""
        if self.crosses_new_year:
            return self.model_dump()
        return {
            "name": self.name,
            "onset_search_start": self.starts,
            "reference_onset": max(self.starts, reference_onset or DEFAULT_REFERENCE_ONSET),
            "last_issue_date": self.ends,
        }


def refuse_crossing_new_year(season: SeasonWindow) -> SeasonWindow:
    """A season a request may save: stored seasons keep the shape releases that may be
    rolled back to read, and that shape ends in the year it starts."""
    if season.crosses_new_year:
        raise ValueError(
            f"the season ends on {season.ends}, before it starts on {season.starts}; a season "
            "that runs into the next year is not supported yet"
        )
    return season


StorableSeason = Annotated[SeasonWindow, AfterValidator(refuse_crossing_new_year)]


class SeasonPreset(BaseModel):
    """A season people already work in, and the countries where it is the usual one."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    window: SeasonWindow
    countries: tuple[str, ...] = ()


def parse_preset(entry: Mapping) -> SeasonPreset:
    window = {key: value for key, value in entry.items() if key not in ("id", "countries")}
    return SeasonPreset(
        id=entry["id"],
        window=SeasonWindow.model_validate(window),
        countries=tuple(str(code).upper() for code in entry.get("countries") or ()),
    )


@functools.cache
def season_presets() -> tuple[SeasonPreset, ...]:
    return tuple(parse_preset(entry) for entry in get_packaged_seasons())


def default_season(country: str | None = None) -> SeasonWindow:
    """The season a workspace with none of its own works in: the preset that is usual
    in its country (Ethiopia's Kiremt), else the fallback season."""
    usual = next((preset for preset in season_presets() if country in preset.countries), None)
    return usual.window if usual else SeasonWindow()


def _on(year: int, month_day: str) -> date:
    return date.fromisoformat(f"{year:04d}-{month_day}")


def _spoken(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def spoken_date(month_day: str) -> str:
    """``06-01`` → ``1 June``."""
    day = datetime.strptime(f"2001-{month_day}", "%Y-%m-%d")
    return f"{day.day} {day:%B}"


SeasonPhase = Literal["upcoming", "in_season", "ended"]


class SeasonState(BaseModel):
    """Where one season stands on a given day: the season a forecast plans."""

    model_config = ConfigDict(frozen=True)

    window: SeasonWindow
    phase: SeasonPhase
    # The year the season starts in.
    year: int
    first_issue_date: date
    last_issue_date: date
    # The latest issue date the season has reached; None before it starts.
    issued_through: date | None
    days_until_start: int | None = None
    # When the season after this one opens; set once this one has ended.
    next_season_start: date | None = None
    # An ended season the request named by year, forecast again on purpose.
    re_forecast: bool = False

    @computed_field
    @property
    def label(self) -> str:
        return self.window.label(self.year)

    @computed_field
    @property
    def summary(self) -> str:
        season = self.label
        if self.phase == "upcoming":
            return (
                f"{season} has not started: the first issue date is "
                f"{_spoken(self.first_issue_date)}, {self.days_until_start} days away."
            )
        if self.phase == "in_season":
            return (
                f"{season} is under way: issue dates from {_spoken(self.first_issue_date)} "
                f"to {_spoken(self.issued_through)} so far, the last on "
                f"{_spoken(self.last_issue_date)}."
            )
        if self.re_forecast:
            return (
                f"Re-forecast of {season}, which ran from {_spoken(self.first_issue_date)} "
                f"to {_spoken(self.last_issue_date)}."
            )
        return (
            f"{season} ended on {_spoken(self.last_issue_date)}; the next season starts on "
            f"{_spoken(self.next_season_start)}."
        )

    @property
    def refusal(self) -> str | None:
        """Why this season can't be forecast now, in the user's terms; None when it can."""
        if self.phase == "upcoming":
            return self.summary
        if self.phase == "ended" and not self.re_forecast:
            return f"{self.summary} To forecast it again, choose {self.label} as the season."
        return None


def resolve_season(window: SeasonWindow, today: date, year: int | None = None) -> SeasonState:
    """The season a forecast made on ``today`` plans: the one under way, else the one
    starting this year, unless ``year`` names another. Pure; the clock is ``today``."""
    season_year = year if year is not None else window.start_year_on(today)
    first, last = window.issue_dates_in(season_year)
    common = {
        "window": window,
        "year": season_year,
        "first_issue_date": first,
        "last_issue_date": last,
    }
    if today < first:
        return SeasonState(
            **common, phase="upcoming", issued_through=None, days_until_start=(first - today).days
        )
    if today <= last:
        return SeasonState(**common, phase="in_season", issued_through=today)
    return SeasonState(
        **common,
        phase="ended",
        issued_through=last,
        next_season_start=_next_season_start(window, today),
        re_forecast=year is not None,
    )


def _next_season_start(window: SeasonWindow, today: date) -> date:
    this_year = _on(today.year, window.starts)
    return this_year if today < this_year else _on(today.year + 1, window.starts)


def blend_season_window(blend_params: Mapping, requested: SeasonWindow | None) -> SeasonWindow:
    """The season a blend forecast runs over. It starts on the onset search start the
    blend was trained on; the name and end come from the request when one is given.
    A blend scores one calendar year at a time, so its season can't run into the
    next. Raises ValueError when the combination is not a season it can forecast."""
    starts = blend_params.get("cutoff_month_day") or DEFAULT_SEASON_START
    named = {"name": requested.name, "ends": requested.ends} if requested else {}
    window = SeasonWindow(
        **{"ends": blend_params.get("issue_end_month_day") or DEFAULT_SEASON_END, **named},
        starts=starts,
    )
    if window.crosses_new_year:
        raise ValueError(
            f"the blend searches for onset from {spoken_date(starts)} and scores one calendar "
            f"year at a time, so its season can't end on {spoken_date(window.ends)}"
        )
    return window
