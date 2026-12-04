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

    def attrs(self, steps: tuple[int, ...]) -> dict:
        return {
            "label": self.label,
            "units": self.units,
            "kind": self.kind,
            "encoding": self.encoding.attrs(),
            "display": {"colormap": self.colormap, "smooth": self.smooth},
            "step": {"unit": self.step_unit, "values": list(steps)},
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
