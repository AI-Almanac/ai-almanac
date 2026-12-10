"""Copy a run's cloud-hosted files to disk so a local benchmark or blend can read them.

The scoring engine and the blending workflow open observation and model files by
path, so a run on this machine reads gs:// and s3:// sources from local copies kept
under the app's cache folder. Copies are reused by later runs until the object is
replaced.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ai_almanac.paths import cache_dir
from ai_almanac.server.services import object_store
from ai_almanac.server.services.data_paths import CloudPath, file_glob, is_cloud_uri
from ai_almanac.server.services.romp import model_file_names, model_file_pattern, obs_file_pattern

# A few downloads at once fill a laptop's link without swamping it.
_CONCURRENT_COPIES = 4


def local_copy_dir(path: CloudPath) -> Path:
    return cache_dir() / "cloud-sources" / path.scheme / path.bucket / path.key


def _inside(folder: Path, name: str) -> Path:
    target = (folder / name).resolve()
    if not target.is_relative_to(folder.resolve()):
        raise ValueError(f"Refusing to copy {name!r} outside {folder}")
    return target


def _relative_name(folder: CloudPath, obj: CloudPath) -> str:
    return obj.key.removeprefix(f"{folder.key}/") if folder.key else obj.key


def _is_current(copy: Path, version: tuple[int, float]) -> bool:
    if not copy.is_file():
        return False
    stat = copy.stat()
    return (stat.st_size, stat.st_mtime) == version


def _copy_if_changed(obj: CloudPath, destination: Path) -> None:
    version = object_store.object_version(obj)
    if _is_current(destination, version):
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    object_store.download(obj, destination)
    # The copy carries the object's modified time, so a replaced object is copied again.
    os.utime(destination, (version[1], version[1]))


def copy_cloud_folder(uri: str, glob: str, keep: Callable[[str], bool] = lambda _: True) -> Path:
    """Copy the files under `uri` matching `glob` (and `keep`) to disk; return their folder."""
    path = CloudPath.parse(uri)
    folder = local_copy_dir(path)
    folder.mkdir(parents=True, exist_ok=True)
    copies = [
        (obj, _inside(folder, name))
        for obj in object_store.list_files(path, glob)
        if keep(name := _relative_name(path, obj))
    ]
    with ThreadPoolExecutor(_CONCURRENT_COPIES) as pool:
        # Consuming the results re-raises the first failed copy.
        list(pool.map(lambda copy: _copy_if_changed(*copy), copies))
    return folder


def copy_cloud_file(uri: str) -> Path:
    """Copy one gs:// or s3:// file to disk; return the copy."""
    obj = CloudPath.parse(uri)
    destination = local_copy_dir(obj)
    _copy_if_changed(obj, destination)
    return destination


def _local_file(value: str) -> str:
    return str(copy_cloud_file(value)) if is_cloud_uri(value) else value


def _scored_model_files(config: dict) -> Callable[[str], bool]:
    names = model_file_names(config)
    return (lambda _: True) if names is None else names.__contains__


def with_local_copies(config: dict) -> dict:
    """The benchmark config, with cloud observation and model folders replaced by local copies."""
    folders = [
        ("obs_dir", "observations", obs_file_pattern(config), lambda _: True),
        ("model_dir", "model forecasts", model_file_pattern(config), _scored_model_files(config)),
    ]
    local = dict(config)
    for key, label, pattern, keep in folders:
        if is_cloud_uri(config.get(key)):
            print(f"==> Copying {label} from {config[key]}", flush=True)
            local[key] = str(copy_cloud_folder(config[key], file_glob(pattern), keep))
    return local


def with_local_blend_copies(config: dict) -> dict:
    """The blend config, with cloud observations and model files replaced by local copies."""
    local = dict(config)
    if is_cloud_uri(config.get("obs_dir")):
        print(f"==> Copying observations from {config['obs_dir']}", flush=True)
        # Blends saved before the pattern was recorded read every file in the folder.
        glob = file_glob(config.get("obs_file_pattern") or "*")
        local["obs_dir"] = str(copy_cloud_folder(config["obs_dir"], glob))
    model_files = config.get("model_files") or {}
    if any(is_cloud_uri(uri) for uris in model_files.values() for uri in uris):
        print("==> Copying model forecasts from cloud storage", flush=True)
    local["model_files"] = {
        name: [_local_file(uri) for uri in uris] for name, uris in model_files.items()
    }
    return local
