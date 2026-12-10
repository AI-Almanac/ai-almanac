"""Listing cloud folders matches a source's file pattern against its own folder."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from ai_almanac.server.services import object_store
from ai_almanac.server.services.data_paths import CloudPath
from tests.range_read_fs import RangeReadFileSystem

_ANY_FILE = Path(__file__)


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = ["open-data/obs/1998.nc", "open-data/obs/notes.txt", "open-data/obs/daily/1998.nc"]
    fs = RangeReadFileSystem(dict.fromkeys(keys, _ANY_FILE))
    monkeypatch.setattr(object_store, "filesystem", lambda scheme: fs)


@pytest.mark.parametrize(
    ("glob", "expected"),
    [
        ("*.nc", ["s3://open-data/obs/1998.nc"]),
        ("daily/*.nc", ["s3://open-data/obs/daily/1998.nc"]),
        ("missing/*.nc", []),
    ],
)
def test_a_pattern_matches_files_in_its_own_folder_only(
    archive: None, glob: str, expected: list[str]
) -> None:
    listed = object_store.list_files(CloudPath.parse("s3://open-data/obs"), glob)
    assert [obj.uri for obj in listed] == expected


class _SlowObjects:
    """Writes each object in two halves, pausing between them until every writer is halfway."""

    def __init__(self, content: bytes, writers: int) -> None:
        self.content = content
        self.halfway = threading.Barrier(writers)

    def get_file(self, key: str, destination: str) -> None:
        half = len(self.content) // 2
        with open(destination, "wb") as file:
            file.write(self.content[:half])
            file.flush()
            self.halfway.wait(timeout=5)
            file.write(self.content[half:])


def test_concurrent_copies_of_one_object_each_publish_a_whole_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = bytes(range(256)) * 64
    objects = _SlowObjects(content, writers=2)
    monkeypatch.setattr(object_store, "filesystem", lambda scheme: objects)
    destination = tmp_path / "1998.nc"
    errors: list[Exception] = []

    def copy() -> None:
        try:
            object_store.download(CloudPath.parse("s3://open-data/obs/1998.nc"), destination)
        except Exception as exc:
            errors.append(exc)

    copies = [threading.Thread(target=copy) for _ in range(2)]
    for thread in copies:
        thread.start()
    for thread in copies:
        thread.join()

    assert errors == []
    assert destination.read_bytes() == content
    assert [p.name for p in tmp_path.iterdir()] == ["1998.nc"]


def test_a_failed_copy_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Unreachable:
        def get_file(self, key: str, destination: str) -> None:
            Path(destination).write_bytes(b"half")
            raise ConnectionError("reset by peer")

    monkeypatch.setattr(object_store, "filesystem", lambda scheme: _Unreachable())

    with pytest.raises(ConnectionError):
        object_store.download(CloudPath.parse("s3://open-data/obs/1998.nc"), tmp_path / "1998.nc")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("deployment_mode", "anonymous"), [("shared", True), ("personal", False)])
def test_only_a_personal_install_reads_s3_with_its_own_credentials(
    monkeypatch: pytest.MonkeyPatch, deployment_mode: str, anonymous: bool
) -> None:
    from ai_almanac.settings import settings

    monkeypatch.setattr(settings, "deployment_mode", deployment_mode)
    monkeypatch.setattr(object_store, "_aws_credentials_available", lambda: True)

    assert object_store.filesystem("s3").anon is anonymous
