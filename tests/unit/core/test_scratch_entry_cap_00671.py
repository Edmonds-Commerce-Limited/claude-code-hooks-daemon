"""The daemon pass caps one entry's share of the deadline (Plan 00671 Task 2.7).

A large live entry first in the rotation must not starve its small siblings. The clock is
injected: the scandir seam moves it, so nothing here sleeps.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_AUTO_APPLY_MAX_INODES,
    SCRATCH_AUTO_APPLY_SECONDS,
)
from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, LivenessInputs
from claude_code_hooks_daemon.core.scratch_sweep import SweepReport, run_sweep
from claude_code_hooks_daemon.core.scratch_verdict import Verdict
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
from tests.support.scratch_tree import ScratchTree, build_scratch_tree, quiet_project_git

_DAY = 86400.0
_ACTIONABLE = {Verdict.DISPOSABLE, Verdict.UNCERTAIN}
#: What the daemon pass allows one entry, in seconds, and a jump that overruns it.
_SHARE = 0.25
_CAP = SCRATCH_AUTO_APPLY_SECONDS * _SHARE
_OVER_CAP = _CAP + 0.75


class _Clock:
    """A budget clock that jumps when the walk lists a named entry."""

    def __init__(self, jumps: dict[str, float]) -> None:
        self.jumps = jumps
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def scandir(self, path: str) -> Any:
        self.now += self.jumps.get(Path(path).name, 0.0)
        return os.scandir(path)


def _tree(tmp_path: Path, now: float, *names: str) -> ScratchTree:
    tree = build_scratch_tree(tmp_path)
    for name in names:
        tree.file(f"{name}/a.txt", b"alpha")
        tree.set_tree_mtime(name, now - 3 * _DAY)
    return tree


def _budget(clock: _Clock, share: float | None) -> WalkBudget:
    return WalkBudget(
        seconds=SCRATCH_AUTO_APPLY_SECONDS,
        max_inodes=SCRATCH_AUTO_APPLY_MAX_INODES,
        clock=clock.clock,
        entry_share=share,
    )


def _sweep(
    tree: ScratchTree,
    now: float,
    clock: _Clock,
    budget: WalkBudget,
    *,
    resume_from: str | None = None,
) -> SweepReport:
    config = ScratchConfig()
    return run_sweep(
        resolve_sweep_root(
            tree.root,
            project_root=tree.base / "project",
            config=config,
            reference_roots=("untracked/repos",),
        ),
        config=config,
        now=now,
        budget=budget,
        inputs=LivenessInputs(
            cwds={1: Path("/elsewhere")},
            background=BackgroundRecords(()),
            min_age_minutes=30,
            now=now,
        ),
        project_root=tree.base / "project",
        project_git=quiet_project_git(tree.base / "project"),
        scandir=clock.scandir,
        resume_from=resume_from,
    )


def _row(report: SweepReport, name: str) -> Any:
    return next(row for row in report.rows if row.name == name)


_SMALL = tuple(f"s{index:02d}" for index in range(13))


class TestALargeEntryCannotStarveItsSiblings:
    def test_every_small_entry_is_judged_in_the_same_pass(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, _SHARE), resume_from="big")
        for name in _SMALL:
            row = _row(report, name)
            assert row.walk_complete, name
            assert row.verdict in _ACTIONABLE, name

    def test_the_large_entry_is_stuck_and_names_the_cli_sweep(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, _SHARE), resume_from="big")
        big = _row(report, "big")
        assert big.verdict is Verdict.STUCK
        assert not big.walk_complete
        assert any("hooks-daemon scratch-sweep" in reason for reason in big.reasons)

    def test_without_a_share_the_large_entry_is_walked_whole(self, tmp_path: Path) -> None:
        # The CLI path: no share, so the same jump is well inside the whole deadline.
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, None), resume_from="big")
        assert _row(report, "big").walk_complete
        assert _row(report, "big").verdict in _ACTIONABLE

    def test_a_deadline_stop_names_the_cli_sweep_too(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", "small")
        clock = _Clock({"big": 1e9})
        report = _sweep(tree, now, clock, _budget(clock, None), resume_from="big")
        assert any("hooks-daemon scratch-sweep" in reason for reason in _row(report, "big").reasons)


class TestTheRotationStillMoves:
    def test_a_spent_deadline_still_moves_the_first_entry(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": 1e9})
        first = _sweep(tree, now, clock, _budget(clock, _SHARE), resume_from="big")
        assert first.resume_from == "s00"
        clock.now = 0.0
        second = _sweep(
            tree,
            now,
            clock,
            _budget(clock, _SHARE),
            resume_from=first.resume_from,
        )
        assert all(_row(second, name).walk_complete for name in _SMALL)
        assert not _row(second, "big").walk_complete

    def test_a_capped_entry_does_not_stop_the_walk_or_end_the_rotation(
        self, tmp_path: Path
    ) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, _SHARE), resume_from="big")
        assert report.resume_from is None


class TestTheRemainingDeadlineWins:
    def test_a_cap_larger_than_what_is_left_ends_on_the_deadline(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c", "d", "e")
        # a to d spend 4.4 of 5 s, each inside the cap; e's 0.7 s overruns the 0.6 s left,
        # though not the cap of 1.25 s.
        clock = _Clock({"a": 1.1, "b": 1.1, "c": 1.1, "d": 1.1, "e": 0.7})
        budget = _budget(clock, _SHARE)
        report = _sweep(tree, now, clock, budget)
        assert budget.spent_reason.startswith("walk deadline reached")
        assert _row(report, "e").verdict is Verdict.STUCK
        assert all(_row(report, name).walk_complete for name in "abcd")

    def test_a_capped_entry_alone_leaves_the_shared_budget_unspent(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", "small")
        clock = _Clock({"big": _OVER_CAP})
        budget = _budget(clock, _SHARE)
        _sweep(tree, now, clock, budget, resume_from="big")
        assert budget.spent_reason == ""


class TestACappedEntryIsNeverRemovable:
    def test_no_actionable_verdict_and_no_hold(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big", *_SMALL)
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, _SHARE), resume_from="big")
        big = _row(report, "big")
        assert big.verdict not in _ACTIONABLE
        assert big.verdict is Verdict.STUCK
        assert not big.ttl_hold

    def test_a_capped_entry_stays_stuck_when_other_entries_hold_pointers(
        self, tmp_path: Path
    ) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "big")
        clock = _Clock({"big": _OVER_CAP})
        report = _sweep(tree, now, clock, _budget(clock, _SHARE))
        assert _row(report, "big").verdict is Verdict.STUCK


class TestTheShareIsValidated:
    @pytest.mark.parametrize("share", [0.0, -0.5, 1.5])
    def test_a_share_outside_zero_to_one_is_refused(self, share: float) -> None:
        with pytest.raises(ValueError, match="share"):
            WalkBudget(seconds=5, max_inodes=10, entry_share=share)

    def test_the_daemon_constant_is_a_quarter(self) -> None:
        from claude_code_hooks_daemon.core import scratch_apply

        assert scratch_apply.SCRATCH_AUTO_APPLY_ENTRY_SHARE == _SHARE
