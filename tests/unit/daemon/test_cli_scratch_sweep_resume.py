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
        tree.file(f"{name}/a.txt", b"alpha")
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


class TestAWalkCutShortResumes:
    def test_the_next_dry_run_starts_after_the_entry_that_ran_out(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b", "c", "d")
        assert _dry_run(tree, _SlowOn("b"), now) == 0
        assert _walked(capsys.readouterr().out) == {"a"}
        assert _dry_run(tree, _SlowOn("b"), now) == 0
        assert _walked(capsys.readouterr().out) == {"c", "d", "a"}

    def test_the_housekeeping_step_packs_past_an_entry_too_large_for_one_run(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _due(tree, now, "a", "b", "c", "d")
        slow = _SlowOn("b")
        code = run_scratch_sweep_apply_step(
            tree.base / "project",
            scandir=slow.scandir,
            wall_clock=lambda: now,
            budget_clock=slow.clock,
            process_cwds=lambda: _ELSEWHERE,
        )
        assert code == 0
        out = capsys.readouterr().out
        assert "deferred: untracked/scratch/b" in out
        assert (tree.root / "b" / "a.txt").exists()
        assert sorted(path.name for path in tree.root.iterdir() if path.name != ".gitignore") == [
            "b"
        ]
