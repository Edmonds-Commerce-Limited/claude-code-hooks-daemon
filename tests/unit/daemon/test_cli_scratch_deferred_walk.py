"""A walk that cannot finish an entry defers that entry, not the whole run (issue #608).

The classification walk shares one deadline and one inode cap across a scratch root.
When it runs out on a large entry, that entry (and every entry after it) is kept for
this run and reported as deferred; the entries it did classify are still swept by the
housekeeping step and may still be nominated for review. An entry whose walk did not
finish is never archived. Everything runs through the real parser, the real sweep on a
real git project, the real archive store and GNU tar.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project

from claude_code_hooks_daemon.core.scratch_review import ReviewStore
from claude_code_hooks_daemon.core.scratch_review_markers import prompt_nonce
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_scratch_sweep,
    run_scratch_sweep_apply_step,
)

_DAY = 86400.0
_SESSION = "s-20261101T000000Z-abcdefgh"
_ELSEWHERE = {1: Path("/elsewhere")}
#: Far past any walk budget, so the walk stops inside the slow entry.
_JUMP_SECONDS = 1e9


class _SlowEntry:
    """A monotonic clock that jumps past the walk deadline whenever the walk lists ``name``."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def scandir(self, path: str) -> Any:
        if Path(path).name == self.name:
            self.now += _JUMP_SECONDS
        return os.scandir(path)


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


@pytest.fixture
def now() -> float:
    return time.time() + 3 * _DAY


class _SlowOnListings(_SlowEntry):
    """Jumps past the deadline only on the chosen listings of ``name`` (1 is the first)."""

    def __init__(self, name: str, *listings: int) -> None:
        super().__init__(name)
        self.listings = frozenset(listings)
        self.seen = 0

    def scandir(self, path: str) -> Any:
        if Path(path).name == self.name:
            self.seen += 1
            if self.seen in self.listings:
                self.now += _JUMP_SECONDS
        return os.scandir(path)


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _due(tree: ScratchTree, rel: str, now: float, name: str = "a.txt") -> None:
    tree.file(f"{rel}/{name}", b"alpha")
    tree.set_tree_mtime(rel, now - 5 * _DAY)


def _step(tree: ScratchTree, slow: _SlowEntry, now: float) -> int:
    return run_scratch_sweep_apply_step(
        _project(tree),
        scandir=slow.scandir,
        wall_clock=lambda: now,
        budget_clock=slow.clock,
        process_cwds=lambda: _ELSEWHERE,
    )


def _request(tree: ScratchTree, slow: _SlowEntry, now: float, *names: str) -> int:
    args = build_parser().parse_args(["scratch-sweep", "request", *names, "--reason", "old"])
    args.project_root = _project(tree)
    return cmd_scratch_sweep(
        args,
        scandir=slow.scandir,
        wall_clock=lambda: now,
        budget_clock=slow.clock,
        process_cwds=lambda: _ELSEWHERE,
    )


class TestTheHousekeepingStepDefersOnlyTheUnfinishedEntry:
    def test_the_classified_entry_is_swept_and_the_unfinished_one_kept(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "old", now)
        _due(tree, "zbig", now)
        assert _step(tree, _SlowEntry("zbig"), now) == 0
        captured = capsys.readouterr()
        assert not (tree.root / "old").exists()
        assert (tree.root / "zbig" / "a.txt").read_bytes() == b"alpha"
        assert "removed 1 entry" in captured.out
        assert "deferred: untracked/scratch/zbig" in captured.out
        assert "refused" not in captured.err

    def test_an_unfinished_session_directory_defers_its_children_only(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "old", now)
        _due(tree, f"{_SESSION}/big", now)
        _due(tree, f"{_SESSION}/small", now)
        assert _step(tree, _SlowEntry("big"), now) == 0
        out = capsys.readouterr().out
        assert not (tree.root / "old").exists()
        assert (tree.root / _SESSION / "big" / "a.txt").exists()
        assert (tree.root / _SESSION / "small" / "a.txt").exists()
        assert f"deferred: untracked/scratch/{_SESSION}/big" in out

    def test_an_entry_holding_git_data_is_held_while_another_is_unfinished(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        # An unfinished entry may hold a gitdir or alternates pointer into it.
        _due(tree, "store", now, name="objects/pack/p.pack")
        _due(tree, "zbig", now)
        assert _step(tree, _SlowEntry("zbig"), now) == 0
        assert (tree.root / "store" / "objects" / "pack" / "p.pack").exists()
        assert "removed 0 entries" in capsys.readouterr().out

    def test_an_entry_deferred_only_by_the_apply_classification_is_reported(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        # Review of #608: the deferred list is the apply pass's own, not the first look's.
        _due(tree, "old", now)
        _due(tree, "zbig", now)
        slow = _SlowOnListings("zbig", 2)
        assert _step(tree, slow, now) == 0
        out = capsys.readouterr().out
        assert slow.seen >= 2
        assert not (tree.root / "old").exists()
        assert (tree.root / "zbig" / "a.txt").read_bytes() == b"alpha"
        assert "deferred: untracked/scratch/zbig" in out

    def test_an_entry_deferred_only_by_the_first_look_is_swept_and_not_reported(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "zbig", now)
        assert _step(tree, _SlowOnListings("zbig", 1), now) == 0
        out = capsys.readouterr().out
        assert not (tree.root / "zbig").exists()
        assert "removed 1 entry" in out
        assert "deferred" not in out

    def test_an_unreadable_entry_is_deferred_and_the_rest_swept(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "old", now)
        _due(tree, "locked", now)
        code = run_scratch_sweep_apply_step(
            _project(tree),
            scandir=tree.refusing_scandir("locked"),
            wall_clock=lambda: now,
            process_cwds=lambda: _ELSEWHERE,
        )
        assert code == 0
        assert not (tree.root / "old").exists()
        assert (tree.root / "locked" / "a.txt").exists()
        assert "deferred: untracked/scratch/locked" in capsys.readouterr().out


class TestARequestDefersOnlyTheUnfinishedEntry:
    def test_the_unfinished_entry_is_dropped_and_reported(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "old", now)
        _due(tree, "zbig", now)
        assert _request(tree, _SlowEntry("zbig"), now, "old", "zbig") == 0
        captured = capsys.readouterr()
        nonce = prompt_nonce(captured.out)
        assert nonce is not None
        request = ReviewStore(_project(tree) / "untracked" / "scratch-review").read_request(nonce)
        assert request is not None
        assert [entry.name for entry in request.entries] == ["old"]
        assert "deferred: zbig" in captured.err
        assert (tree.root / "zbig" / "a.txt").exists()

    def test_a_request_of_only_unfinished_entries_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, "zbig", now)
        assert _request(tree, _SlowEntry("zbig"), now, "zbig") == 1
        err = capsys.readouterr().err
        assert "deferred: zbig" in err
        assert not (_project(tree) / "untracked" / "scratch-review" / "requests").exists()
