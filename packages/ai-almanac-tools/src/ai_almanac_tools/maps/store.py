"""Where a job's map stores live and how one is written, the same on every host.

Keys are ``{job_id}/derived/maps/{MAPS_VERSION}/{source}/{name}/<zarr key>``. The
root group is written last, so its presence marks a complete store.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Store objects are served as immutable for a year: any change to how a store is
# built (encodings, adapters, grid tolerances) must bump the version.
MAPS_VERSION = "v1"
ROOT_MARKER = "zarr.json"


def store_prefix(source: str, name: str) -> str:
    """A store's place relative to the job's derived outputs."""
    return f"maps/{MAPS_VERSION}/{source}/{name}"


def write_order(objects: dict[str, bytes]) -> list[str]:
    """Keys with the root group last: a store whose root exists is complete."""
    return sorted(objects, key=lambda key: key == ROOT_MARKER)


def season_store_objects(season_path: Path) -> dict[str, bytes]:
    """The raw rainfall store of one model's season file. The file is read one
    issue date at a time, so a global season never sits in memory whole.
    Raises ``IrregularGrid`` when the season's points are not on a regular grid."""
    import xarray as xr

    from .fields import raw_forecast_fields
    from .writer import store_objects

    with xr.open_dataset(season_path, engine="h5netcdf", chunks={"time": 1}) as season:
        return store_objects(raw_forecast_fields(season))


def publish_season_store(
    season_path: Path,
    model_id: str,
    write: Callable[[str, bytes], None],
    *,
    concurrency: int = 1,
) -> int:
    """Write a model's raw rainfall store through ``write(name, data)``, ``name``
    relative to the job's derived outputs. Every object but the root is written
    ``concurrency`` at a time; the root goes last. Returns the object count."""
    objects = season_store_objects(season_path)
    prefix = store_prefix("raw", model_id)
    root = objects.pop(ROOT_MARKER)
    with ThreadPoolExecutor(concurrency) as pool:
        list(pool.map(lambda key: write(f"{prefix}/{key}", objects[key]), objects))
    write(f"{prefix}/{ROOT_MARKER}", root)
    return len(objects) + 1
