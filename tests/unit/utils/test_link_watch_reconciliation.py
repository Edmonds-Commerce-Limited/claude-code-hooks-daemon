"""How the directory watch and the link index reconcile what the kernel reports (Plan 00652 Task 2.8).

Follow-up to the independent security review: a directory is identified by its
watch descriptor and inode, never by its path alone; a mount over a watched
directory (which raises no inotify event) and a directory's own mode change are
noticed; a verification's work on new directories is bounded like the rest. Where
anything is ambiguous the watch is given up and the full check answers.
"""

from __future__ import annotations

import errno
import os
import select
import struct
import sys
import time
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index, link_watch
from claude_code_hooks_daemon.utils.link_index import (
    LinkIndex,
    arm_checked,
    build_link_index,
)
from claude_code_hooks_daemon.utils.link_watch import DirectoryWatch, WatchEvents

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="inotify is Linux only")


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "dummy").write_bytes(b"x")
    root = tmp_path / "proj"
    (root / "plain").mkdir(parents=True)
    (root / "other").mkdir()
    return root


def _watched(root: Path) -> LinkIndex:
    index = build_link_index(str(root))
    assert index.watching
    return index


def _event(wd: int, mask: int, name: bytes = b"") -> bytes:
    padded = name + b"\0" * (-len(name) % 4 + (4 if not name else 0))
    return struct.pack("iIII", wd, mask, 0, len(padded)) + padded


class _FakeKernel:
    """Hands out chosen watch descriptors and queued event bytes in place of inotify."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.next_wds: list[int] = []
        self.queue: list[bytes] = []
        self.removed: list[int] = []
        monkeypatch.setattr(link_watch, "_add_watch", lambda fd, path, mask: self.next_wds.pop(0))
        monkeypatch.setattr(link_watch, "_rm_watch", lambda fd, wd: self.removed.append(wd))
        monkeypatch.setattr(link_watch, "_read", self._read)

    def _read(self, fd: int) -> bytes:
        if not self.queue:
            raise BlockingIOError
        return self.queue.pop(0)


class TestEventsAreKeyedByDescriptor:
    def test_the_delayed_end_of_a_replaced_directory_does_not_drop_its_successor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = _FakeKernel(monkeypatch)
        watch = DirectoryWatch.open()
        assert watch is not None
        kernel.next_wds = [7, 8]
        assert watch.arm("/proj/sub")
        assert watch.arm("/proj/sub")  # the name now holds another directory
        assert kernel.removed == [7]
        kernel.queue = [_event(7, link_watch.IN_IGNORED)]
        events = watch.drain()
        assert events == WatchEvents(frozenset(), frozenset())
        kernel.queue = [_event(8, link_watch.IN_DELETE_SELF)]
        later = watch.drain()
        assert later == WatchEvents(frozenset(), frozenset({"/proj/sub"}))
        watch.close()

    def test_an_event_for_a_reused_descriptor_names_only_its_current_path(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = _FakeKernel(monkeypatch)
        watch = DirectoryWatch.open()
        assert watch is not None
        kernel.next_wds = [3, 3]
        assert watch.arm("/proj/a")
        watch.forget("/proj/a")
        assert watch.arm("/proj/b")  # the kernel handed the number out again
        kernel.queue = [_event(3, link_watch.IN_CREATE, b"x")]
        events = watch.drain()
        assert events == WatchEvents(frozenset({"/proj/b"}), frozenset())
        watch.close()

    def test_a_descriptor_that_ended_is_not_reported_twice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = _FakeKernel(monkeypatch)
        watch = DirectoryWatch.open()
        assert watch is not None
        kernel.next_wds = [5]
        assert watch.arm("/proj/sub")
        kernel.queue = [_event(5, link_watch.IN_DELETE_SELF) + _event(5, link_watch.IN_IGNORED)]
        events = watch.drain()
        assert events == WatchEvents(frozenset(), frozenset({"/proj/sub"}))
        assert watch.watched_count == 0
        watch.close()

    def test_a_directory_replaced_while_held_is_armed_anew_and_its_old_end_ignored(
        self, tmp_path: Path
    ) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        (tmp_path / "sub").mkdir()
        assert watch.arm(str(tmp_path / "sub"))
        held = os.open(tmp_path / "sub", os.O_RDONLY | os.O_DIRECTORY)
        (tmp_path / "sub").rmdir()
        (tmp_path / "sub").mkdir()
        assert watch.arm(str(tmp_path / "sub"))
        os.close(held)
        events = watch.drain()
        assert events is not None
        assert str(tmp_path / "sub") not in events.gone
        (tmp_path / "sub" / "x").write_bytes(b"1")
        later = watch.drain()
        assert later is not None
        assert later.changed == {str(tmp_path / "sub")}
        watch.close()


class TestADirectorysOwnModeChange:
    def test_a_chmod_of_a_watched_directory_names_it(self, tmp_path: Path) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        assert watch.arm(str(tmp_path))
        tmp_path.chmod(0o755)
        events = watch.drain()
        assert events is not None
        assert events.changed == {str(tmp_path)}
        watch.close()

    def test_a_chmod_of_an_entry_changes_no_entry_list(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_bytes(b"x")
        watch = DirectoryWatch.open()
        assert watch is not None
        assert watch.arm(str(tmp_path))
        (tmp_path / "f").chmod(0o600)
        events = watch.drain()
        assert events is not None
        assert events.changed == frozenset()
        watch.close()

    def test_a_directory_that_can_no_longer_be_listed_gives_the_full_checks_answer(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        real = os.scandir

        def refuse(path: str) -> object:
            if os.fspath(path) == str(tree / "plain"):
                raise PermissionError(errno.EACCES, "refused")
            return real(path)

        monkeypatch.setattr(os, "scandir", refuse)
        (tree / "plain").chmod(0o700)
        result = index.verify()
        assert not result.complete
        assert "cannot be listed" in result.reason
        assert not index.watching


class TestAMountOverAWatchedDirectory:
    def test_a_quiet_mount_table_is_not_a_change(self) -> None:
        fd = link_watch._open_mount_table()
        try:
            assert not link_watch._mount_table_changed(fd)
        finally:
            os.close(fd)

    def test_a_mount_table_that_cannot_be_polled_counts_as_changed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Refusing:
            def register(self, fd: int, mask: int) -> None:
                return None

            def poll(self, timeout: int) -> list[tuple[int, int]]:
                raise OSError(errno.EBADF, "bad")

        monkeypatch.setattr(select, "poll", Refusing)
        assert link_watch._mount_table_changed(0)

    def test_a_changed_mount_table_cannot_be_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        assert watch.arm(str(tmp_path))
        assert watch.drain() is not None
        monkeypatch.setattr(link_watch, "_mount_table_changed", lambda fd: True)
        assert watch.drain() is None
        watch.close()

    def test_a_watch_that_cannot_see_mounts_is_not_opened(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse() -> int:
            raise OSError(errno.EACCES, "refused")

        monkeypatch.setattr(link_watch, "_open_mount_table", refuse)
        assert DirectoryWatch.open() is None

    def test_after_a_mount_the_index_gives_the_full_checks_answer(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        # A mount raises no entry event; the table says it happened. What is under the
        # mount is a link that no watch of the covered directory could have reported.
        (tree / "plain" / "hidden").symlink_to(tree.parent / "outside" / "dummy")
        monkeypatch.setattr(link_watch, "_mount_table_changed", lambda fd: True)
        result = index.verify().required()
        assert str(tree / "plain") in result.holding
        assert not index.watching

    def test_a_closed_watch_gives_back_its_mount_table_descriptor(self) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        mount_fd = watch._mount_table_fd
        watch.close()
        with pytest.raises(OSError):
            os.fstat(mount_fd)


class TestArmingNamesTheDirectoryItWatches:
    def test_a_directory_swapped_for_another_while_arming_is_refused(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        real = link_index._lstat
        calls: list[str] = []

        def swapped(path: str) -> os.stat_result | OSError:
            found = real(path)
            calls.append(path)
            if isinstance(found, os.stat_result) and len(calls) == 2:
                fields = list(found)
                fields[1] += 1  # st_ino
                return os.stat_result(fields)
            return found

        monkeypatch.setattr(link_index, "_lstat", swapped)
        assert arm_checked(watch, str(tree / "plain")) is None
        watch.close()

    def test_a_directory_that_vanished_is_refused(self, tree: Path) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        assert arm_checked(watch, str(tree / "missing")) is None
        watch.close()

    def test_a_directory_removed_after_arming_is_refused(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        real_arm = watch.arm

        def arm_then_remove(path: str) -> bool:
            armed = real_arm(path)
            Path(path).rmdir()
            return armed

        monkeypatch.setattr(watch, "arm", arm_then_remove)
        assert arm_checked(watch, str(tree / "other")) is None
        watch.close()

    def test_a_directory_that_stays_is_returned_with_its_stat(self, tree: Path) -> None:
        watch = DirectoryWatch.open()
        assert watch is not None
        found = arm_checked(watch, str(tree / "plain"))
        assert found is not None
        assert found.st_ino == os.lstat(tree / "plain").st_ino
        watch.close()


class TestAnEndWithoutAParentEvent:
    def test_the_watch_is_given_up_and_the_full_check_answers(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        assert index._watch is not None
        gone = frozenset({str(tree / "plain")})
        monkeypatch.setattr(index._watch, "drain", lambda: WatchEvents(frozenset(), gone))
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        result = index.verify().required()
        assert str(tree / "plain") in result.holding
        assert not index.watching


class TestNewDirectoriesAreBounded:
    def _make_new_directories(self, tree: Path, count: int) -> None:
        for number in range(count):
            (tree / "plain" / f"n{number}").mkdir()

    def test_past_the_relist_cap_the_full_check_answers_stale(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        self._make_new_directories(tree, 6)
        monkeypatch.setattr(link_index, "VERIFY_RELIST_CAP", 3)
        result = index.verify()
        assert not result.complete
        assert "stale" in result.reason

    def test_within_the_cap_every_new_directory_is_listed_and_watched(self, tree: Path) -> None:
        index = _watched(tree)
        self._make_new_directories(tree, 6)
        (tree / "plain" / "n5" / "deep").mkdir()
        (tree / "plain" / "n5" / "deep" / "late").symlink_to(tree.parent / "outside" / "dummy")
        result = index.verify().required()
        assert str(tree / "plain" / "n5" / "deep") in result.holding
        assert index.watching

    def test_past_the_deadline_mid_way_the_verification_stops(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        self._make_new_directories(tree, 6)
        clock = [0.0]
        real_list = link_index._list

        def slow_list(path: str, stat: os.stat_result | None) -> link_index._Listing:
            clock[0] += 10.0
            return real_list(path, stat)

        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], time_ns=time.time_ns)
        monkeypatch.setattr(link_index, "time", fake_time)
        monkeypatch.setattr(link_index, "_list", slow_list)
        monkeypatch.setattr(link_index, "VERIFY_DEADLINE_SECONDS", 25.0)
        result = index.verify()
        assert not result.complete
        assert "deadline" in result.reason
        assert not index.watching
