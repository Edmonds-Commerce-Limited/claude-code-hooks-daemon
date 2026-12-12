"""A directory replaced at the same path must never hide the links in its replacement (Plan 00652 Task 2.8).

The security review of the directory watch (L1) reproduced a leak: a directory
removed and recreated at the same path while a process still held the old one
open (an fd, or a cwd) delays the old directory's self-deletion event. The
index kept the OLD listing for the path, never watched the new directory, and
then dropped the path by name when the delayed event came, so links made in the
replacement stayed invisible for good. The answer must equal what a full walk
of the tree finds, whatever order the events arrive in.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index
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
    outside.mkdir()
    (outside / "dummy").write_bytes(b"x")
    root = tmp_path / "proj"
    (root / "sub" / "inner").mkdir(parents=True)
    (root / "other").mkdir()
    return root


def _target(root: Path) -> Path:
    return root.parent / "outside" / "dummy"


def _walked_links(root: Path) -> set[str]:
    """Every link entry under ``root``, found by a plain walk (the ground truth)."""
    found: set[str] = set()
    for directory, names, files in os.walk(root, followlinks=False):
        for name in (*names, *files):
            path = Path(directory) / name
            if path.is_symlink():
                found.add(str(path))
    return found


def _seen(index: LinkIndex) -> set[str]:
    return set(index.verify().required().links)


def _watched(root: Path) -> LinkIndex:
    index = build_link_index(str(root))
    assert index.watching
    return index


def _replace(directory: Path) -> None:
    for child in sorted(directory.rglob("*"), reverse=True):
        if child.is_dir() and not child.is_symlink():
            child.rmdir()
        else:
            child.unlink()
    directory.rmdir()
    directory.mkdir()


class TestAReplacedDirectoryHeldOpen:
    def test_a_link_made_in_the_replacement_is_seen(self, tree: Path) -> None:
        index = _watched(tree)
        assert _seen(index) == set()
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        try:
            _replace(tree / "sub")
            (tree / "sub" / "x").symlink_to(_target(tree))
            for _ in range(3):
                assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}
        finally:
            os.close(held)

    def test_it_is_still_seen_after_the_old_directory_is_released(self, tree: Path) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        _replace(tree / "sub")
        (tree / "sub" / "x").symlink_to(_target(tree))
        assert _seen(index) == _walked_links(tree)
        os.close(held)
        # The delayed self-deletion of the old directory arrives now.
        assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}
        (tree / "sub" / "later").symlink_to(_target(tree))
        assert _seen(index) == _walked_links(tree)
        assert len(_walked_links(tree)) == 2

    def test_a_link_made_after_the_release_is_seen(self, tree: Path) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        _replace(tree / "sub")
        assert _seen(index) == set()
        os.close(held)
        assert _seen(index) == set()
        (tree / "sub" / "x").symlink_to(_target(tree))
        assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}

    def test_a_process_whose_cwd_is_in_the_old_directory(self, tree: Path) -> None:
        index = _watched(tree)
        holder = subprocess.Popen(["sleep", "60"], cwd=tree / "sub")
        try:
            _replace(tree / "sub")
            (tree / "sub" / "x").symlink_to(_target(tree))
            for _ in range(3):
                assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}
        finally:
            holder.kill()
            holder.wait()
        assert _seen(index) == _walked_links(tree)
        (tree / "sub" / "y").symlink_to(_target(tree))
        assert _seen(index) == _walked_links(tree)

    def test_a_nested_directory_replaced_while_held(self, tree: Path) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub" / "inner", os.O_RDONLY | os.O_DIRECTORY)
        try:
            _replace(tree / "sub" / "inner")
            (tree / "sub" / "inner" / "x").symlink_to(_target(tree))
            assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "inner" / "x")}
        finally:
            os.close(held)
        assert _seen(index) == _walked_links(tree)

    def test_replaced_twice_while_held(self, tree: Path) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        try:
            _replace(tree / "sub")
            assert _seen(index) == set()
            _replace(tree / "sub")
            (tree / "sub" / "x").symlink_to(_target(tree))
            assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}
        finally:
            os.close(held)

    def test_the_replacement_is_watched_for_later_changes(self, tree: Path) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        try:
            _replace(tree / "sub")
            assert _seen(index) == set()
            (tree / "sub" / "x").symlink_to(_target(tree))
            assert _seen(index) == {str(tree / "sub" / "x")}
        finally:
            os.close(held)


class TestTheDelayedEventOrdering:
    def test_the_self_deletion_before_the_parent_events(self, tree: Path) -> None:
        index = _watched(tree)
        _replace(tree / "sub")  # nothing holds it: every event is prompt
        (tree / "sub" / "x").symlink_to(_target(tree))
        assert _seen(index) == _walked_links(tree) == {str(tree / "sub" / "x")}
        assert index.watching

    def test_an_event_for_a_path_that_was_replaced_never_drops_the_new_listing(
        self, tree: Path
    ) -> None:
        index = _watched(tree)
        held = os.open(tree / "sub", os.O_RDONLY | os.O_DIRECTORY)
        _replace(tree / "sub")
        (tree / "sub" / "x").symlink_to(_target(tree))
        _seen(index)
        os.close(held)
        for _ in range(3):
            assert _seen(index) == {str(tree / "sub" / "x")}
