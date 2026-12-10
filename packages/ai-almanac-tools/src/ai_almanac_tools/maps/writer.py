"""A FieldSet serialised as Zarr v3 objects (key -> bytes), ready for any storage.

Layout::

    zarr.json                 group, attrs {"format": FORMAT}
    issue, lat, lon           coordinate arrays
    <variable>/zarr.json      group, attrs = the variable's descriptor
    <variable>/0              uint codes, issue x step x lat x lon, full resolution

Chunks hold one issue's every step over a tile of up to TILE x TILE cells, so a
regional map loads one issue date in one request.
"""

from __future__ import annotations

import numpy as np
import zarr
from zarr.codecs import GzipCodec
from zarr.storage import MemoryStore

from .fields import Field, FieldSet

FORMAT = "almanac-fields/1"
TILE = 256
_GZIP_LEVEL = 6


def chunk_shape(steps: int, ny: int, nx: int) -> tuple[int, int, int, int]:
    return (1, steps, min(ny, TILE), min(nx, TILE))


def _coordinate(root: zarr.Group, name: str, values: np.ndarray) -> None:
    array = root.create_array(
        name,
        shape=values.shape,
        dtype=values.dtype,
        compressors=[GzipCodec(level=_GZIP_LEVEL)],
        dimension_names=(name,),
    )
    array[:] = values


def _write_field(root: zarr.Group, field: Field) -> None:
    variable = field.variable
    group = root.create_group(variable.name, attributes=variable.attrs(field.steps))
    issues, steps, ny, nx = field.data.shape
    codes = group.create_array(
        "0",
        shape=(issues, steps, ny, nx),
        dtype=variable.encoding.dtype,
        chunks=chunk_shape(steps, ny, nx),
        fill_value=0,
        compressors=[GzipCodec(level=_GZIP_LEVEL)],
        dimension_names=("issue", "step", "lat", "lon"),
    )
    for issue in range(issues):
        codes[issue] = variable.encoding.encode(field.data[issue].values.astype("float64"))


def store_objects(fields: FieldSet) -> dict[str, bytes]:
    buffers: dict = {}
    root = zarr.open_group(MemoryStore(buffers), mode="w", zarr_format=3)
    root.attrs.update({**fields.attrs, "format": FORMAT})
    _coordinate(root, "issue", fields.issue_days)
    _coordinate(root, "lat", fields.lats)
    _coordinate(root, "lon", fields.lons)
    for field in fields.fields:
        _write_field(root, field)
    return {key: buffer.to_bytes() for key, buffer in buffers.items()}
