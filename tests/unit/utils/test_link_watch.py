"""The directory watch behind the warm link index (Plan 00652 Task 2.8).

Synthetic trees under ``tmp_path`` only. The watch must be exact where it
answers (an entry added, removed or renamed in a watched directory is reported
by the next drain) and must refuse to answer, never guess, where it cannot be.
"""

from __future__ import annotations

import errno
import os
import struct
import sys
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_watch
from claude_code_hooks_daemon.utils.link_watch import DirectoryWatch, watchable_filesystem

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="inotify is Linux only")


def _open() -> DirectoryWatch:
    watch = DirectoryWatch.open()
    assert watch is not None
    return watch


def _event(wd: int, mask: int, name: bytes = b"") -> bytes:
    padded = name + b"\0" * (-len(name) % 4 + (4 if not name else 0))
    return struct.pack("iIII", wd, mask, 0, len(padded)) + padded


class TestArmAndDrain:
    def test_a_quiet_watch_reports_nothing(self, tmp_path: Path) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        events = watch.drain()
        assert events is not None
        assert events.changed == frozenset()
        assert events.gone == frozenset()

    def test_an_added_entry_names_its_directory(self, tmp_path: Path) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        (tmp_path / "link").symlink_to("/nowhere")
        events = watch.drain()
        assert events is not None
        assert events.changed == {str(tmp_path)}

    def test_a_removed_entry_names_its_directory(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_bytes(b"x")
        watch = _open()
        assert watch.arm(str(tmp_path))
        (tmp_path / "f").unlink()
        events = watch.drain()
        assert events is not None
        assert events.changed == {str(tmp_path)}

    def test_a_renamed_file_names_its_directory(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_bytes(b"x")
        watch = _open()
        assert watch.arm(str(tmp_path))
        (tmp_path / "f").rename(tmp_path / "g")
        events = watch.drain()
        assert events is not None
        assert events.changed == {str(tmp_path)}

    def test_a_drain_consumes_what_it_reported(self, tmp_path: Path) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        (tmp_path / "f").write_bytes(b"x")
        assert watch.drain() is not None
        events = watch.drain()
        assert events is not None
        assert events.changed == frozenset()

    def test_a_removed_directory_is_gone(self, tmp_path: Path) -> None:
        child = tmp_path / "child"
        child.mkdir()
        watch = _open()
        assert watch.arm(str(tmp_path))
        assert watch.arm(str(child))
        child.rmdir()
        events = watch.drain()
        assert events is not None
        assert str(child) in events.gone
        assert str(tmp_path) in events.changed

    def test_a_renamed_directory_cannot_be_trusted(self, tmp_path: Path) -> None:
        (tmp_path / "child").mkdir()
        watch = _open()
        assert watch.arm(str(tmp_path))
        assert watch.arm(str(tmp_path / "child"))
        (tmp_path / "child").rename(tmp_path / "moved")
        assert watch.drain() is None

    def test_a_forgotten_directory_reports_nothing(self, tmp_path: Path) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        watch.forget(str(tmp_path))
        (tmp_path / "f").write_bytes(b"x")
        events = watch.drain()
        assert events is not None
        assert events.changed == frozenset()

    def test_a_closed_watch_cannot_be_trusted(self, tmp_path: Path) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        watch.close()
        assert watch.drain() is None
        assert not watch.arm(str(tmp_path))

    def test_the_count_follows_what_is_armed(self, tmp_path: Path) -> None:
        (tmp_path / "child").mkdir()
        watch = _open()
        assert watch.arm(str(tmp_path))
        assert watch.arm(str(tmp_path / "child"))
        assert watch.watched_count == 2
        watch.forget(str(tmp_path / "child"))
        assert watch.watched_count == 1


class TestRefusals:
    def test_an_overflowed_queue_cannot_be_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        chunks = [_event(-1, link_watch.IN_Q_OVERFLOW)]

        def fake_read(fd: int) -> bytes:
            if chunks:
                return chunks.pop()
            raise BlockingIOError(errno.EAGAIN, "empty")

        monkeypatch.setattr(link_watch, "_read", fake_read)
        assert watch.drain() is None

    def test_an_unmounted_directory_cannot_be_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))
        wd = next(iter(watch._paths))  # the one armed directory
        chunks = [_event(wd, link_watch.IN_UNMOUNT)]

        def fake_read(fd: int) -> bytes:
            if chunks:
                return chunks.pop()
            raise BlockingIOError(errno.EAGAIN, "empty")

        monkeypatch.setattr(link_watch, "_read", fake_read)
        assert watch.drain() is None

    def test_a_read_failure_cannot_be_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = _open()
        assert watch.arm(str(tmp_path))

        def refuse(fd: int) -> bytes:
            raise OSError(errno.EIO, "refused")

        monkeypatch.setattr(link_watch, "_read", refuse)
        assert watch.drain() is None

    def test_a_directory_that_cannot_be_armed_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = _open()

        def refuse(fd: int, path: bytes, mask: int) -> int:
            raise OSError(errno.ENOSPC, "watch limit")

        monkeypatch.setattr(link_watch, "_add_watch", refuse)
        assert not watch.arm(str(tmp_path))

    def test_a_directory_armed_twice_under_two_names_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One watch cannot say which of two paths changed (a bind mount of one directory)."""
        (tmp_path / "other").mkdir()
        watch = _open()
        assert watch.arm(str(tmp_path))
        wd = next(iter(watch._paths))
        monkeypatch.setattr(link_watch, "_add_watch", lambda fd, path, mask: wd)
        assert not watch.arm(str(tmp_path / "other"))

    def test_a_file_is_not_armed(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_bytes(b"x")
        assert not _open().arm(str(tmp_path / "f"))

    def test_a_link_is_not_followed_when_armed(self, tmp_path: Path) -> None:
        (tmp_path / "real").mkdir()
        (tmp_path / "ln").symlink_to(tmp_path / "real")
        assert not _open().arm(str(tmp_path / "ln"))

    def test_no_watch_where_inotify_cannot_start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse() -> int:
            raise OSError(errno.EMFILE, "too many instances")

        monkeypatch.setattr(link_watch, "_init", refuse)
        assert DirectoryWatch.open() is None

    def test_no_watch_off_linux(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        assert DirectoryWatch.open() is None

    def test_a_dropped_watch_gives_its_descriptor_back(self, tmp_path: Path) -> None:
        watch = _open()
        fd = watch._fd
        del watch
        with pytest.raises(OSError):
            os.fstat(fd)


_LOCAL = "30 1 0:27 / / rw - ext4 /dev/sda1 rw"


class TestWatchableFilesystem:
    def test_a_local_filesystem_is_watchable(self) -> None:
        assert watchable_filesystem("/proj", mountinfo=_LOCAL)

    def test_the_mount_holding_the_root_decides(self) -> None:
        table = _LOCAL + "\n31 30 0:28 / /proj rw - nfs4 host:/x rw"
        assert not watchable_filesystem("/proj/sub", mountinfo=table)

    def test_a_longer_mount_point_wins_over_a_shorter_prefix(self) -> None:
        table = "30 1 0:27 / / rw - nfs4 h:/x rw\n31 30 0:28 / /proj rw - btrfs /dev/b rw"
        assert watchable_filesystem("/proj", mountinfo=table)

    def test_a_sibling_with_the_same_prefix_does_not_count(self) -> None:
        table = _LOCAL + "\n31 30 0:28 / /project rw - nfs4 h:/x rw"
        assert watchable_filesystem("/proj", mountinfo=table)

    def test_a_network_mount_inside_the_root_is_not_watchable(self) -> None:
        table = _LOCAL + "\n31 30 0:28 / /proj/mnt rw - fuse.sshfs h:/x rw"
        assert not watchable_filesystem("/proj", mountinfo=table)

    def test_an_escaped_mount_point_is_read(self) -> None:
        table = _LOCAL + "\n31 30 0:28 / /my\\040proj rw - nfs4 h:/x rw"
        assert not watchable_filesystem("/my proj", mountinfo=table)

    def test_an_unreadable_table_is_not_watchable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(self: Path, *args: object, **kwargs: object) -> str:
            raise OSError(errno.EACCES, "refused")

        monkeypatch.setattr(Path, "read_text", refuse)
        assert not watchable_filesystem("/proj")

    def test_a_table_naming_no_mount_for_the_root_is_not_watchable(self) -> None:
        assert not watchable_filesystem("/proj", mountinfo="")

    def test_the_real_table_answers_for_a_temp_directory(self, tmp_path: Path) -> None:
        assert watchable_filesystem(str(tmp_path)) in (True, False)
