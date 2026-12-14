"""Unit tests for the spill storage mechanics (save_text_file, encode_segment, session_dir, private_root)."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from magimoire.spill.store import (
    encode_segment,
    is_errno,
    private_root,
    save_text_file,
    session_dir,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("web_fetch.txt", "web_fetch.txt"),
        ("a-B_9.z", "a-B_9.z"),
        ("../etc/passwd", "..~002Fetc~002Fpasswd"),
        ("a/b", "a~002Fb"),
        ("~", "~007E"),
        (".", "~002E"),
        ("..", "~002E~002E"),
        ("", "~"),
    ],
)
def test_encode_segment(raw: str, expected: str) -> None:
    """encode_segment produces one safe path segment from untrusted input."""
    assert encode_segment(raw) == expected


def test_session_dir_is_stable_per_session() -> None:
    """session_dir is deterministic and session-scoped under root."""
    dir1 = session_dir("/spill", "sess-1")
    assert dir1 == session_dir("/spill", "sess-1")
    assert Path(dir1).parent == Path("/spill")
    assert Path(dir1).name.startswith("session-")
    assert len(Path(dir1).name.split("-")[1]) == 12
    assert session_dir("/spill", "sess-2") != dir1


def test_save_text_file_writes_under_session_dir(tmp_path: Path) -> None:
    """save_text_file writes content under the session dir and reports bytes."""
    saved = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "r.txt",
            "content": "héllo",
        }
    )
    assert Path(saved["path"]).read_text(encoding="utf-8") == "héllo"
    assert saved["bytes"] == len("héllo".encode())
    assert str(Path(saved["path"]).parent) == session_dir(str(tmp_path), "sess-1")
    assert Path(saved["path"]).name.endswith("-r.txt")


def test_save_text_file_sanitizes_traversal_name(tmp_path: Path) -> None:
    """A traversal-shaped suggested name becomes one safe leaf segment."""
    saved = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "../../evil",
            "content": "x",
        }
    )
    assert str(Path(saved["path"]).parent) == session_dir(str(tmp_path), "sess-1")
    assert "/.." not in saved["path"]


def test_save_text_file_creates_owner_only_permissions(tmp_path: Path) -> None:
    """The session dir and file are created owner-only (0700 / 0600)."""
    saved = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "r.txt",
            "content": "x",
        }
    )
    dir_stat = os.stat(Path(saved["path"]).parent)
    file_stat = os.stat(saved["path"])
    if os.name != "nt":  # Windows does not support Unix file modes
        assert (dir_stat.st_mode & 0o777) == 0o700
        assert (file_stat.st_mode & 0o777) == 0o600


def test_save_text_file_distinct_paths_for_same_name(tmp_path: Path) -> None:
    """Two saves of the same name produce distinct paths."""
    a = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "r.txt",
            "content": "a",
        }
    )
    b = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "r.txt",
            "content": "b",
        }
    )
    assert a["path"] != b["path"]


def test_private_root_is_stable_and_absolute() -> None:
    """private_root returns a stable absolute directory under the temp dir."""
    first = private_root()
    assert os.path.isabs(first)
    assert private_root() == first


def test_isErrno_matches_system_error_code() -> None:
    """is_errno matches errno codes and rejects non-matches."""
    err = OSError(errno.ENOENT, "boom")
    assert is_errno(err, "ENOENT") is True
    assert is_errno(err, "EPERM") is False
    assert is_errno("not an error", "ENOENT") is False
    assert is_errno(OSError("no code"), "ENOENT") is False


@pytest.mark.asyncio
async def test_save_text_file_name_collision_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """save_text_file retries on FileExistsError (name collision)."""
    real_open = os.open
    call_count = [0]
    target_dir = session_dir(str(tmp_path), "sess-1")

    def fake_open(path, flags, mode=0o600, *args, **kwargs):
        # Background tasks in the same process also use os.open; only count
        # this probe's save path so their writes cannot shift the retry count.
        text = str(path)
        if not text.startswith(target_dir) or not text.endswith("-r.txt"):
            return real_open(path, flags, mode, *args, **kwargs)
        call_count[0] += 1
        if call_count[0] == 1:
            raise FileExistsError(17, "File exists", path)
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", fake_open)

    saved = save_text_file(
        {
            "root": str(tmp_path),
            "sessionId": "sess-1",
            "suggestedName": "r.txt",
            "content": "hello",
        }
    )
    assert Path(saved["path"]).read_text(encoding="utf-8") == "hello"
    assert call_count[0] == 2  # First call failed, second succeeded


@pytest.mark.asyncio
async def test_save_text_file_write_failure_propagates(tmp_path: Path) -> None:
    """save_text_file propagates write errors."""
    from unittest.mock import patch

    def fake_write(fd, data):
        raise OSError("write failed")

    with (
        patch("magimoire.spill.store._write_to_fd", fake_write),
        pytest.raises(OSError, match="write failed"),
    ):
        save_text_file(
            {
                "root": str(tmp_path),
                "sessionId": "sess-1",
                "suggestedName": "r.txt",
                "content": "hello",
            }
        )
