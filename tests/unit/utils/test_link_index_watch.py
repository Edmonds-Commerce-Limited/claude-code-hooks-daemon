"""A warm link index is proved current by a directory watch, not a stat per directory (Plan 00652 Task 2.8).

Whatever the tree size, a warm verification must cost a handful of syscalls,
and every change made after the build (a link added, retargeted, removed, a
directory renamed or replaced) must show in the very next verification, or the
verification must stop (deny). Synthetic trees under ``tmp_path`` only.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index, link_watch
from claude_code_hooks_daemon.utils.link_index import LinkIndex, build_link_index

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="inotify is Linux only")


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    (outside / "sub").mkdir(parents=True)
    (outside / "dummy").write_bytes(b"x")
    root = tmp_path / "proj"
    for number in range(40):
        (root / f"d{number:02d}" / "inner").mkdir(parents=True)
    (root / "plain").mkdir()
    (root / "d00" / "flink").symlink_to(outside / "dummy")
    return root


def _watched(root: Path) -> LinkIndex:
    index = build_link_index(str(root))
    assert index.watching
    return index


def _found(index: LinkIndex) -> tuple[set[str], set[str]]:
    result = index.verify().required()
    return set(result.holding), set(result.directory_links)


class TestWarmCost:
    def test_a_warm_verification_stats_no_directory_but_the_root(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        calls: list[str] = []
        real = link_index._lstat

        def counting(path: str) -> os.stat_result | OSError:
            calls.append(path)
            return real(path)

        monkeypatch.setattr(link_index, "_lstat", counting)
        assert index.verify().complete
        assert index.verify().complete
        assert calls == [str(tree), str(tree)]
        assert index.directory_count_for_tests() > 80

    def test_a_warm_verification_lists_no_directory(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)

        def refuse(path: str, stat: os.stat_result | None) -> object:
            raise AssertionError(f"re-listed {path}")

        monkeypatch.setattr(link_index, "_list", refuse)
        assert index.verify().complete


class TestChangesAfterTheBuildAreSeen:
    def test_a_new_link(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(tree / "plain") in holding
        assert index.watching

    def test_a_link_in_a_directory_whose_mtime_was_reset(self, tree: Path) -> None:
        index = _watched(tree)
        before = os.lstat(tree / "plain")
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        os.utime(tree / "plain", ns=(before.st_atime_ns, before.st_mtime_ns), follow_symlinks=False)
        holding, _ = _found(index)
        assert str(tree / "plain") in holding

    def test_a_link_retargeted_to_a_directory(self, tree: Path) -> None:
        index = _watched(tree)
        replacement = tree / "d00" / "tmp"
        replacement.symlink_to(tree.parent / "outside" / "sub")
        replacement.replace(tree / "d00" / "flink")
        _, directory_links = _found(index)
        assert str(tree / "d00" / "flink") in directory_links

    def test_a_link_whose_target_became_a_directory_with_no_change_beside_it(
        self, tree: Path
    ) -> None:
        index = _watched(tree)
        dummy = tree.parent / "outside" / "dummy"
        dummy.unlink()
        dummy.mkdir()
        _, directory_links = _found(index)
        assert str(tree / "d00" / "flink") in directory_links

    def test_a_removed_link(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "d00" / "flink").unlink()
        holding, _ = _found(index)
        assert str(tree / "d00") not in holding

    def test_a_new_deep_subtree_made_in_one_step(self, tree: Path) -> None:
        index = _watched(tree)
        deep = tree / "plain" / "x" / "y" / "z"
        deep.mkdir(parents=True)
        (deep / "late").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(deep) in holding
        # ... and a link added later inside it is seen too: the new directories are watched.
        (deep.parent / "later").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(deep.parent) in holding

    def test_a_directory_renamed_with_its_link(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "d00").rename(tree / "moved")
        holding, _ = _found(index)
        assert str(tree / "moved") in holding
        assert str(tree / "d00") not in holding
        assert not index.watching

    def test_a_directory_replaced_by_a_new_one_of_the_same_name(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "d00" / "flink").unlink()
        (tree / "d00" / "inner").rmdir()
        (tree / "d00").rmdir()
        (tree / "d00").mkdir()
        (tree / "d00" / "fresh").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(tree / "d00") in holding
        # The replacement is watched: a link added to it afterwards is seen.
        (tree / "d00" / "more").symlink_to(tree.parent / "outside" / "dummy")
        assert index.verify().required().links.count(str(tree / "d00" / "more")) == 1

    def test_a_directory_removed_with_its_subtree(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "d00" / "flink").unlink()
        (tree / "d00" / "inner").rmdir()
        (tree / "d00").rmdir()
        holding, _ = _found(index)
        assert not any(path.startswith(str(tree / "d00")) for path in holding)
        assert str(tree / "d00" / "inner") not in index.verify().required().holding

    def test_a_directory_replaced_by_a_link_to_a_directory(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "plain").rmdir()
        (tree / "plain").symlink_to(tree.parent / "outside" / "sub")
        holding, directory_links = _found(index)
        assert str(tree) in holding
        assert str(tree / "plain") in directory_links

    def test_the_root_replaced(self, tree: Path) -> None:
        index = _watched(tree)
        stash = tree.parent / "stash"
        tree.rename(stash)
        tree.mkdir()
        (tree / "late").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(tree) in holding

    def test_a_long_run_of_changes(self, tree: Path) -> None:
        index = _watched(tree)
        for number in range(30):
            holder = tree / f"d{number:02d}" / "inner"
            (holder / f"l{number}").symlink_to(tree.parent / "outside" / "dummy")
            holding, _ = _found(index)
            assert str(holder) in holding
            (holder / f"l{number}").unlink()
            holding, _ = _found(index)
            assert str(holder) not in holding
        assert index.watching


class TestFailClosed:
    def test_past_the_relist_cap_the_verification_is_stale(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        monkeypatch.setattr(link_index, "VERIFY_RELIST_CAP", 0)
        result = index.verify()
        assert not result.complete
        assert "stale" in result.reason

    def test_past_the_deadline_the_verification_stops(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        monkeypatch.setattr(link_index, "VERIFY_DEADLINE_SECONDS", -1.0)
        result = index.verify()
        assert not result.complete
        assert "deadline" in result.reason
        # A deadline miss keeps the watch: it may pass on the next check.
        monkeypatch.undo()
        assert index.watching
        assert index.verify().complete

    def test_an_overflowed_kernel_queue_falls_back_to_the_full_check(self, tree: Path) -> None:
        index = _watched(tree)
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        assert index._watch is not None
        index._watch.close()
        holding, _ = _found(index)
        assert str(tree / "plain") in holding
        assert not index.watching

    def test_an_unreadable_root_stops(self, tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        index = _watched(tree)
        real = os.lstat

        def refuse(path: str | os.PathLike[str]) -> os.stat_result:
            if os.fspath(path) == str(tree):
                raise PermissionError(errno.EACCES, "refused")
            return real(path)

        monkeypatch.setattr(os, "lstat", refuse)
        result = index.verify()
        assert not result.complete
        assert "unreadable" in result.reason

    def test_a_tree_past_the_cap_overflows(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        monkeypatch.setattr(link_index, "BUILD_DIRECTORY_CAP", 2)
        assert not index.verify().complete
        assert index.overflowed
        assert index.directory_count_for_tests() == 0

    def test_a_new_directory_past_the_cap_overflows(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        monkeypatch.setattr(link_index, "BUILD_DIRECTORY_CAP", index.directory_count_for_tests())
        (tree / "plain" / "new").mkdir()
        assert not index.verify().complete
        assert index.overflowed

    def test_a_link_whose_target_cannot_be_told_stops(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _watched(tree)
        real = os.stat

        def refuse(path: str | os.PathLike[str], *, follow_symlinks: bool = True) -> os.stat_result:
            if os.fspath(path) == str(tree / "d00" / "flink"):
                raise PermissionError(errno.EACCES, "refused")
            return real(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(os, "stat", refuse)
        assert not index.verify().complete

    def test_a_released_index_stops_and_gives_up_its_watch(self, tree: Path) -> None:
        index = _watched(tree)
        index.release("gone")
        assert not index.verify().complete
        assert not index.watching


class TestNoWatch:
    def test_without_a_watch_every_change_is_still_seen(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(link_watch.DirectoryWatch, "open", classmethod(lambda cls: None))
        index = build_link_index(str(tree))
        assert not index.watching
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(tree / "plain") in holding

    def test_a_directory_that_cannot_be_watched_leaves_the_index_unwatched(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            link_watch,
            "_add_watch",
            lambda fd, path, mask: (_ for _ in ()).throw(OSError(errno.ENOSPC, "limit")),
        )
        index = build_link_index(str(tree))
        assert not index.watching
        (tree / "plain" / "late").symlink_to(tree.parent / "outside" / "dummy")
        holding, _ = _found(index)
        assert str(tree / "plain") in holding

    def test_a_filesystem_the_kernel_may_not_report_on_is_not_watched(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(link_index, "watchable_filesystem", lambda root: False)
        assert not build_link_index(str(tree)).watching

    def test_a_directory_that_cannot_be_listed_leaves_the_index_unwatched(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = os.scandir

        def refuse(path: str) -> object:
            if os.fspath(path) == str(tree / "plain"):
                raise PermissionError(errno.EACCES, "refused")
            return real(path)

        monkeypatch.setattr(os, "scandir", refuse)
        assert not build_link_index(str(tree)).watching

    def test_the_test_hooks_that_damage_an_index_drop_its_watch(self, tree: Path) -> None:
        index = _watched(tree)
        index.corrupt_for_tests()
        assert not index.watching
        result = index.verify()
        assert not result.complete
        assert "corrupt" in result.reason


class TestCache:
    def test_a_lost_watch_is_rebuilt_in_the_background_and_armed_again(self, tree: Path) -> None:
        link_index.prewarm(str(tree))
        link_index.wait_for_link_index(30.0)
        held = link_index._indexes[str(tree)]
        assert held.watching
        (tree / "d00").rename(tree / "moved")
        first = link_index.link_scan_for(str(tree))
        assert first is not None
        assert str(tree / "moved") in first.value.holding
        link_index.wait_for_link_index(30.0)
        fresh = link_index._indexes[str(tree)]
        assert fresh is not held
        assert fresh.watching
        assert not held.watching

    def test_a_lost_watch_starts_one_rebuild_however_often_it_is_asked(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        link_index.prewarm(str(tree))
        link_index.wait_for_link_index(30.0)
        gate = threading.Event()
        builds: list[str] = []
        real_build = link_index.build_link_index

        def held_back(root: str) -> LinkIndex:
            builds.append(root)
            gate.wait(30.0)
            return real_build(root)

        monkeypatch.setattr(link_index, "build_link_index", held_back)
        (tree / "d00").rename(tree / "moved")
        try:
            for _ in range(3):
                assert link_index.link_scan_for(str(tree)) is not None
        finally:
            gate.set()
        link_index.wait_for_link_index(30.0)
        assert len(builds) == 1

    def test_replacing_an_index_releases_its_watch(self, tree: Path) -> None:
        link_index.prewarm(str(tree))
        link_index.wait_for_link_index(30.0)
        held = link_index._indexes[str(tree)]
        link_index.reset_link_indexes()
        assert not held.watching

    def test_an_evicted_index_releases_its_watch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(link_index, "MAX_INDEXES", 1)
        first = tmp_path / "one"
        second = tmp_path / "two"
        first.mkdir()
        second.mkdir()
        link_index.prewarm(str(first))
        link_index.wait_for_link_index(30.0)
        held = link_index._indexes[str(first)]
        link_index.prewarm(str(second))
        link_index.wait_for_link_index(30.0)
        assert str(first) not in link_index._indexes
        assert not held.watching
