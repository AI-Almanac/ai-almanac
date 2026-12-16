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
PreferredDownload = Callable[[str, Path], bool]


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


def _copy_if_changed(obj: CloudPath, destination: Path, prefer: PreferredDownload | None) -> None:
    if prefer and prefer(obj.uri, destination):
        return
    version = object_store.object_version(obj)
    if _is_current(destination, version):
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    object_store.download(obj, destination)
    # The copy carries the object's modified time, so a replaced object is copied again.
    os.utime(destination, (version[1], version[1]))


def _copy_all(copies: list[tuple[CloudPath, Path]], prefer: PreferredDownload | None) -> None:
    with ThreadPoolExecutor(_CONCURRENT_COPIES) as pool:
        # Consuming the results re-raises the first failed copy.
        list(pool.map(lambda copy: _copy_if_changed(*copy, prefer), copies))


def copy_cloud_folder(
    uri: str,
    glob: str,
    keep: Callable[[str], bool] = lambda _: True,
    *,
    prefer: PreferredDownload | None = None,
) -> Path:
    """Copy the files under `uri` matching `glob` (and `keep`) to disk; return their folder."""
    path = CloudPath.parse(uri)
    folder = local_copy_dir(path)
    folder.mkdir(parents=True, exist_ok=True)
    _copy_all(
        [
            (obj, _inside(folder, name))
            for obj in object_store.list_files(path, glob)
            if keep(name := _relative_name(path, obj))
        ],
        prefer,
    )
    return folder


def _local_file(uri: str) -> str:
    return str(local_copy_dir(CloudPath.parse(uri))) if is_cloud_uri(uri) else uri


def copy_cloud_files(uris: list[str], *, prefer: PreferredDownload | None = None) -> dict[str, str]:
    """Copy each gs:// or s3:// file in `uris` to disk; map every uri to the path to read it from."""
    cloud = sorted(set(filter(is_cloud_uri, uris)))
    if cloud:
        print(f"==> Copying {len(cloud)} files from cloud storage", flush=True)
    _copy_all(
        [(CloudPath.parse(uri), local_copy_dir(CloudPath.parse(uri))) for uri in cloud], prefer
    )
    return {uri: _local_file(uri) for uri in uris}


def _scored_model_files(config: dict) -> Callable[[str], bool]:
    names = model_file_names(config)
    return (lambda _: True) if names is None else names.__contains__


def _with_local_folder(
    config: dict,
    key: str,
    label: str,
    pattern: str,
    keep: Callable[[str], bool],
    prefer: PreferredDownload | None,
) -> dict:
    if not is_cloud_uri(config.get(key)):
        return config
    print(f"==> Copying {label} from {config[key]}", flush=True)
    return {
        **config,
        key: str(copy_cloud_folder(config[key], file_glob(pattern), keep, prefer=prefer)),
    }


def with_local_copies(config: dict, *, prefer: PreferredDownload | None = None) -> dict:
    """The benchmark config, with cloud observation and model folders replaced by local copies."""
    local = _with_local_folder(
        config, "obs_dir", "observations", obs_file_pattern(config), lambda _: True, prefer
    )
    local = _with_local_folder(
        local,
        "model_dir",
        "model forecasts",
        model_file_pattern(config),
        _scored_model_files(config),
        prefer,
    )
    params = config.get("romp_params") or {}
    extra = {
        key: value for key in ("nc_mask", "thresh_file") if is_cloud_uri(value := params.get(key))
    }
    if extra:
        copies = copy_cloud_files(list(extra.values()), prefer=prefer)
        params = {**params, **{key: copies[value] for key, value in extra.items()}}
        local = {**local, "romp_params": params}
    ref = params.get("ref_model_dir") or config.get("ref_model_dir")
    if not is_cloud_uri(ref):
        return local
    if ref == config.get("obs_dir"):
        folder = local["obs_dir"]
    else:
        pattern = (config.get("ref_model_config") or {}).get("file_pattern") or obs_file_pattern(
            config
        )
        reference = {**config, "romp_params": {**params, "file_pattern": pattern}}
        folder = str(
            copy_cloud_folder(
                ref, file_glob(pattern), _scored_model_files(reference), prefer=prefer
            )
        )
    return {**local, "ref_model_dir": folder, "romp_params": {**params, "ref_model_dir": folder}}


def with_local_blend_copies(config: dict, *, prefer: PreferredDownload | None = None) -> dict:
    """The blend config, with cloud observations and model files replaced by local copies."""
    # Blends saved before the pattern was recorded read every .nc file in the folder.
    obs_pattern = config.get("obs_file_pattern") or "*.nc"
    local = _with_local_folder(
        config, "obs_dir", "observations", obs_pattern, lambda _: True, prefer
    )
    model_files = config.get("model_files") or {}
    local_paths = copy_cloud_files(
        [uri for uris in model_files.values() for uri in uris], prefer=prefer
    )
    return {
        **local,
        "model_files": {
            name: [local_paths[uri] for uri in uris] for name, uris in model_files.items()
        },
    }
