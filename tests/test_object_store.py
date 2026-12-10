"""Listing cloud folders matches a source's file pattern against its own folder."""

from __future__ import annotations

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
    assert object_store.list_files(CloudPath.parse("s3://open-data/obs"), glob) == expected
