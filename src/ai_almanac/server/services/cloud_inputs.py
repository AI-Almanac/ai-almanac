"""Copy a benchmark's cloud-hosted files to disk so a local run can score them.

The scoring engine opens observation and model files by path, so a run on this
machine reads gs:// and s3:// sources from local copies kept under the app's
cache folder. Copies are reused by later runs until the object is replaced.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from ai_almanac.paths import cache_dir
from ai_almanac.server.services import object_store
from ai_almanac.server.services.data_paths import CLOUD_PREFIXES, CloudPath
from ai_almanac.server.services.romp import model_file_pattern, obs_file_pattern


def is_cloud_uri(value: object) -> bool:
    return isinstance(value, str) and value.startswith(CLOUD_PREFIXES)


def local_copy_dir(path: CloudPath) -> Path:
    return cache_dir() / "cloud-sources" / path.scheme / path.bucket / path.key


def _inside(folder: Path, name: str) -> Path:
    target = (folder / name).resolve()
    if not target.is_relative_to(folder.resolve()):
        raise ValueError(f"Refusing to copy {name!r} outside {folder}")
    return target


def _is_current(copy: Path, version: tuple[int, float]) -> bool:
    size, modified = version
    return copy.is_file() and (copy.stat().st_size, copy.stat().st_mtime) == (size, modified)


def _copy_if_changed(uri: str, destination: Path) -> None:
    version = object_store.object_version(uri)
    if _is_current(destination, version):
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    object_store.download(uri, destination)
    # The copy carries the object's modified time, so a replaced object is copied again.
    os.utime(destination, (version[1], version[1]))


def copy_cloud_folder(uri: str, glob: str, keep: Callable[[str], bool] = lambda _: True) -> Path:
    """Copy the files under `uri` matching `glob` (and `keep`) to disk; return their folder."""
    path = CloudPath.parse(uri)
    folder = local_copy_dir(path)
    folder.mkdir(parents=True, exist_ok=True)
    names = [file.removeprefix(f"{path.uri}/") for file in object_store.list_files(path, glob)]
    for name in filter(keep, names):
        _copy_if_changed(f"{path.uri}/{name}", _inside(folder, name))
    return folder


def _file_glob(pattern: str) -> str:
    return pattern.replace("{}", "*")


def _scored_years(config: dict) -> range | None:
    params = config.get("romp_params") or {}
    model = config.get("model_config") or {}
    start = params.get("start_date") or model.get("start_date")
    end = params.get("end_date") or model.get("end_date")
    if not (start and end):
        return None
    return range(int(str(start)[:4]), int(str(end)[:4]) + 1)


def _model_file_filter(config: dict) -> Callable[[str], bool]:
    years = _scored_years(config)
    if years is None:
        return lambda _: True
    pattern = model_file_pattern(config)
    wanted = {pattern.replace("{}", str(year)) for year in years}
    return wanted.__contains__


def with_local_copies(config: dict) -> dict:
    """The benchmark config, with cloud observation and model folders replaced by local copies."""
    local = dict(config)
    if is_cloud_uri(config.get("obs_dir")):
        print(f"==> Copying observations from {config['obs_dir']}", flush=True)
        local["obs_dir"] = str(
            copy_cloud_folder(config["obs_dir"], _file_glob(obs_file_pattern(config)))
        )
    if is_cloud_uri(config.get("model_dir")):
        print(f"==> Copying model forecasts from {config['model_dir']}", flush=True)
        pattern = model_file_pattern(config)
        local["model_dir"] = str(
            copy_cloud_folder(config["model_dir"], _file_glob(pattern), _model_file_filter(config))
        )
    return local
