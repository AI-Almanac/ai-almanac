"""Integer codes for physical values, so a map's frames are small and GPU-friendly.

Code 0 always means "no data". Codes 1..top cover ``[min, max]`` after a
transform: ``linear`` for bounded values such as probabilities, ``sqrt`` for
heavy-tailed ones such as rainfall, where most of the code range should go to
light amounts. Values outside the range saturate at its ends.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

NODATA = 0

Transform = Literal["linear", "sqrt"]
CodeType = Literal["uint8", "uint16"]


@dataclass(frozen=True)
class Encoding:
    transform: Transform
    min: float
    max: float
    dtype: CodeType = "uint8"

    def __post_init__(self) -> None:
        if not self.max > self.min:
            raise ValueError(f"An encoding's max ({self.max}) must exceed its min ({self.min})")

    @property
    def top(self) -> int:
        return int(np.iinfo(self.dtype).max)

    def encode(self, values: np.ndarray) -> np.ndarray:
        unit = self._forward(np.clip(values, self.min, self.max))
        codes = np.rint(unit * (self.top - 1)) + 1
        return np.where(np.isnan(values), NODATA, codes).astype(self.dtype)

    def decode(self, codes: np.ndarray) -> np.ndarray:
        unit = (codes.astype(float) - 1) / (self.top - 1)
        return np.where(codes == NODATA, np.nan, self._inverse(unit))

    def attrs(self) -> dict:
        return {
            "dtype": self.dtype,
            "transform": self.transform,
            "min": self.min,
            "max": self.max,
            "nodata": NODATA,
        }

    def _forward(self, values: np.ndarray) -> np.ndarray:
        unit = (values - self.min) / (self.max - self.min)
        return np.sqrt(unit) if self.transform == "sqrt" else unit

    def _inverse(self, unit: np.ndarray) -> np.ndarray:
        shaped = unit**2 if self.transform == "sqrt" else unit
        return self.min + shaped * (self.max - self.min)
