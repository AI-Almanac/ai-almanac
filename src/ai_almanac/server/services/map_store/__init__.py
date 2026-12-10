"""Forecast fields quantized into Zarr v3 stores for the browser's map layer.

A store holds one source's variables as integer codes on a regular lat/lon grid,
shaped ``issue x step x lat x lon`` and chunked so one request returns every
step of one issue date. Stores are derived outputs of a complete job: built once
its outputs are published (or on first read), written beside them, and never
changed afterwards. The layout and encodings are described in
``docs/design/forecast-map-rendering.md``.
"""

from ai_almanac_tools.maps.store import MAPS_VERSION, ROOT_MARKER

from .fields import IrregularGrid
from .service import (
    MapSourcesOut,
    NoGriddedMap,
    NoMapStore,
    StoreRef,
    UnreadableForecast,
    is_store_key,
    is_ungridded,
    map_sources,
    onset_store,
    raw_store,
    read_store_object,
)

__all__ = [
    "MAPS_VERSION",
    "ROOT_MARKER",
    "IrregularGrid",
    "MapSourcesOut",
    "NoGriddedMap",
    "NoMapStore",
    "StoreRef",
    "UnreadableForecast",
    "is_store_key",
    "is_ungridded",
    "map_sources",
    "onset_store",
    "raw_store",
    "read_store_object",
]
