"""Tests for fscheck — network filesystem detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_almanac.fscheck import _match_mounts, network_fs_type

_SAMPLE_MOUNTS = """\
sysfs /sys sysfs rw,nosuid,nodev,noexec,relatime 0 0
proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0
devtmpfs /dev devtmpfs rw,nosuid,size=8192k,nr_inodes=4096,mode=755 0 0
/dev/sda1 / ext4 rw,relatime 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev 0 0
server:/data /mnt/data nfs4 rw,relatime 0 0
//server/share /mnt/smb cifs rw,relatime 0 0
/dev/sda2 /mnt/data/local ext4 rw,relatime 0 0
"""


_MOUNTS_NO_ROOT = """\
server:/data /mnt/data nfs4 rw,relatime 0 0
//server/share /mnt/smb cifs rw,relatime 0 0
"""


@pytest.mark.parametrize(
    ("mounts", "path", "expected"),
    [
        (_SAMPLE_MOUNTS, Path("/mnt/data/obs"), "nfs4"),
        # /mnt/data/local is ext4 (longer than /mnt/data nfs4)
        (_SAMPLE_MOUNTS, Path("/mnt/data/local/foo.nc"), "ext4"),
        (_MOUNTS_NO_ROOT, Path("/home/user/file.nc"), None),
        (_SAMPLE_MOUNTS, Path("/home/user"), "ext4"),
        (_SAMPLE_MOUNTS, Path("/mnt/smb/file.db"), "cifs"),
    ],
    ids=["nfs4", "longest-prefix", "no-match", "root", "cifs"],
)
def test_match_mounts(mounts: str, path: Path, expected: str | None) -> None:
    assert _match_mounts(mounts, path) == expected


def test_network_fs_type_never_raises(tmp_path: Path) -> None:
    # Smoke test: should not raise even on edge cases.
    try:
        network_fs_type(Path("/nonexistent/totally/fake/path"))
    except Exception as e:
        pytest.fail(f"network_fs_type raised unexpectedly: {e}")
