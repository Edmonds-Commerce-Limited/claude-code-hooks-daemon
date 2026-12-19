"""scratch-sweep is never silent and resumes a walk the deadline cut short (issue #617).

Runs through the real parser, the real sweep on a real git project, the real
archive store and GNU tar; only the budget clock is driven so the walk deadline
lands on a chosen entry.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project

from claude_code_hooks_daemon.core.scratch_walk_cursor import CURSOR_FILE_NAME
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_scratch_sweep,
    run_scratch_sweep_apply_step,
)

_DAY = 86400.0
_ELSEWHERE = {1: Path("/elsewhere")}
_JUMP_SECONDS = 1e9


class _SlowOn:
    """A budget clock that jumps past the walk deadline whenever the walk lists ``name``."""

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


def _due(tree: ScratchTree, now: float, *names: str) -> None:
    for name in names:
        # A log file: proven to hold no value (P1), so the entry is DISPOSABLE (#857).
        tree.file(f"{name}/a.log", b"alpha")
        tree.set_tree_mtime(name, now - 5 * _DAY)


def _dry_run(tree: ScratchTree, slow: _SlowOn, now: float) -> int:
    args = build_parser().parse_args(["scratch-sweep", "--json", "--root", "untracked/scratch"])
    args.project_root = tree.base / "project"
    return cmd_scratch_sweep(
        args,
        scandir=slow.scandir,
        wall_clock=lambda: now,
        budget_clock=slow.clock,
        process_cwds=lambda: _ELSEWHERE,
    )


def _walked(out: str) -> set[str]:
    document = json.loads(out)
    return {entry["name"] for entry in document["entries"] if entry["walk_complete"]}


class TestProgressIsPrinted:
    def test_a_dry_run_says_what_it_is_walking_on_stderr(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b")
        assert _dry_run(tree, _SlowOn("none"), now) == 0
        captured = capsys.readouterr()
        assert "scratch-sweep: judging 2 entries of" in captured.err
        assert "scratch-sweep: judged 2/2 entries of" in captured.err
        json.loads(captured.out)  # the report on stdout stays pure JSON

    def test_the_housekeeping_step_reports_progress_too(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a")
        slow = _SlowOn("none")
        code = run_scratch_sweep_apply_step(
            tree.base / "project",
            scandir=slow.scandir,
            wall_clock=lambda: now,
            budget_clock=slow.clock,
            process_cwds=lambda: _ELSEWHERE,
        )
        assert code == 0
        assert "scratch-sweep: judging 1 entries of" in capsys.readouterr().err


class _Chunked:
    """A budget clock that runs out on the ``size``-th entry each walk lists.

    The walk deadline is set when a classification starts, so every
    classification walks ``size - 1`` entries to the end and is cut short on
    the next: a scratch root of many entries then takes many runs.
    """

    def __init__(self, size: int) -> None:
        self.size = size
        self.now = 0.0
        self.listed = 0

    def clock(self) -> float:
        return self.now

    def scandir(self, path: str) -> Any:
        name = Path(path).name
        if name == "scratch":
            # Each classification lists the root first: its chunk starts here.
            self.listed = 0
        elif name.startswith("e"):
            self.listed += 1
            if self.listed == self.size:
                self.now += _JUMP_SECONDS
        return os.scandir(path)


def _step(tree: ScratchTree, clock: Any, now: float) -> int:
    return run_scratch_sweep_apply_step(
        tree.base / "project",
        scandir=clock.scandir,
        wall_clock=lambda: now,
        budget_clock=clock.clock,
        process_cwds=lambda: _ELSEWHERE,
    )


def _entries(tree: ScratchTree) -> list[str]:
    return sorted(path.name for path in tree.root.iterdir() if path.name != ".gitignore")


def _cursor_file(tree: ScratchTree) -> Path:
    return tree.base / "project" / ".claude" / "hooks-daemon" / "untracked" / CURSOR_FILE_NAME


class TestAWalkCutShortResumes:
    def test_the_housekeeping_step_deletes_past_an_entry_too_large_for_one_run(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b", "c", "d")
        assert _step(tree, _SlowOn("b"), now) == 0
        capsys.readouterr()
        # The first run deletes a only: its walk starts at the beginning and stops at b.
        assert _entries(tree) == ["b", "c", "d"]
        assert _step(tree, _SlowOn("b"), now) == 0
        assert _entries(tree) == ["b"]
        assert (tree.root / "b" / "a.log").exists()

    def test_every_entry_is_applied_over_runs_of_many_budget_chunks(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        names = [f"e{index:02d}" for index in range(14)]
        _due(tree, now, *names)
        runs = 0
        while _entries(tree) and runs < 3 * len(names):
            before = len(_entries(tree))
            assert _step(tree, _Chunked(3), now) == 0
            runs += 1
            # Each run's apply pass walks from where the last apply stopped.
            assert len(_entries(tree)) < before, (runs, _entries(tree))
        capsys.readouterr()
        assert _entries(tree) == []
        assert runs >= 6

    def test_one_run_starts_every_classification_at_the_same_entry(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "e1", "e2", "e3", "e4", "e5", "e6")
        assert _step(tree, _Chunked(3), now) == 0
        # The first look, the apply pass and the inventory each walked e1 and e2.
        assert _entries(tree) == ["e3", "e4", "e5", "e6"]
        assert json.loads(_cursor_file(tree).read_text(encoding="utf-8")) == {str(tree.root): "e4"}
        capsys.readouterr()


class TestOnlyTheApplyPassMovesTheCursor:
    def test_a_dry_run_starts_at_the_cursor_and_writes_nothing(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b", "c", "d")
        assert _dry_run(tree, _SlowOn("b"), now) == 0
        assert _walked(capsys.readouterr().out) == {"a"}
        assert not _cursor_file(tree).exists()
        _cursor_file(tree).parent.mkdir(parents=True, exist_ok=True)
        _cursor_file(tree).write_text(json.dumps({str(tree.root): "c"}), encoding="utf-8")
        before = _cursor_file(tree).read_bytes()
        assert _dry_run(tree, _SlowOn("b"), now) == 0
        assert _walked(capsys.readouterr().out) == {"c", "d", "a"}
        assert _cursor_file(tree).read_bytes() == before

    def test_status_writes_no_cursor(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b", "c")
        args = build_parser().parse_args(["scratch-sweep", "status"])
        args.project_root = tree.base / "project"
        slow = _SlowOn("b")
        cmd_scratch_sweep(
            args,
            scandir=slow.scandir,
            wall_clock=lambda: now,
            budget_clock=slow.clock,
            process_cwds=lambda: _ELSEWHERE,
        )
        capsys.readouterr()
        assert not _cursor_file(tree).exists()
