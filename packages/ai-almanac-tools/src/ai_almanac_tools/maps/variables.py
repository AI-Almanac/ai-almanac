"""The map variables a store can hold, and how each is encoded and first displayed.

A variable's descriptor is written into its store, so the browser reads labels,
encodings and display defaults from the data instead of hard-coding them.
Encodings are a stored contract: changing one needs a new store version.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .encoding import Encoding

VariableKind = Literal["scalar", "category"]


@dataclass(frozen=True)
class MapVariable:
    name: str
    label: str
    units: str
    step_unit: Literal["day", "week"]
    encoding: Encoding
    colormap: str
    smooth: bool
    kind: VariableKind = "scalar"
    # The last step stands for "after the last lead bin" (onset's "later" bin).
    open_ended: bool = False

    def attrs(self, steps: tuple[int, ...]) -> dict:
        step: dict = {"unit": self.step_unit, "values": list(steps)}
        if self.open_ended:
            step["open_ended"] = True
        return {
            "label": self.label,
            "units": self.units,
            "kind": self.kind,
            "encoding": self.encoding.attrs(),
            "display": {"colormap": self.colormap, "smooth": self.smooth},
            "step": step,
        }


DAILY_RAINFALL = MapVariable(
    name="tp",
    label="Daily rainfall",
    units="mm/day",
    step_unit="day",
    encoding=Encoding("sqrt", 0.0, 250.0),
    colormap="rainfall",
    smooth=True,
)

WEEKLY_RAINFALL = MapVariable(
    name="tp_week",
    label="Weekly rainfall",
    units="mm",
    step_unit="week",
    encoding=Encoding("sqrt", 0.0, 1000.0),
    colormap="rainfall",
    smooth=True,
)

RAW_FORECAST_VARIABLES = (DAILY_RAINFALL, WEEKLY_RAINFALL)

# Probabilities are bounded, so a linear byte (steps of about 0.4%) is finer than they are shown.
_PROBABILITY = Encoding("linear", 0.0, 1.0)


def _onset_chance(step_unit: Literal["day", "week"]) -> MapVariable:
    return MapVariable(
        name="onset_prob",
        label="Chance of onset",
        units="probability",
        step_unit=step_unit,
        encoding=_PROBABILITY,
        colormap="plasma",
        smooth=False,
        open_ended=True,
    )


# Steps are lead bins: weeks 1-4 or days 1-28, then the open-ended "later" bin.
ONSET_CHANCE = {"weekly": _onset_chance("week"), "daily": _onset_chance("day")}
