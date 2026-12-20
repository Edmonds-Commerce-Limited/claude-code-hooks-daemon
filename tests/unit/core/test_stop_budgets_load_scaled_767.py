"""GitHub #767: the Stop path's git budgets follow host load, and say which one ran out.

Two fixed budgets bound the Stop path's git work: the branch stop guard's own budget
and the hourly worktree line's. Fixed, a loaded host turns both into a permanent
"could not judge" / "remote unread": the guard never finishes, and the worktree line's
``ls-remote`` gets only what its one-second budget has left after listing the
worktrees. Both are now the idle-host base scaled by load, under ceilings the Stop
chain's own deadline can afford. And when it was the line's budget, not the remote,
that cut the listing short, the line says so instead of blaming the remote.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import claude_code_hooks_daemon.core.branch_delete_decision as decision_module
from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_stop_gate, worktree_judging
from claude_code_hooks_daemon.utils import load_scaling
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_git

_IDLE = (0.0, 0.0, 0.0)
_LOADED = (64.0, 64.0, 64.0)
_CPUS = 4


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


def _host(monkeypatch: pytest.MonkeyPatch, averages: tuple[float, float, float]) -> None:
    monkeypatch.setattr(load_scaling, "_load_averages", lambda: averages)
    monkeypatch.setattr(load_scaling.os, "cpu_count", lambda: _CPUS)


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin with a pushed main and one worktree ahead of it."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(work, "checkout", "-q", "-B", "main")
    (work / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(work, "add", ".gitignore")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "push", "-q", "-u", "origin", "main")
    _git(work, "remote", "set-head", "origin", "main")
    tree = work / ".claude" / "worktrees" / "agent-one"
    _git(work, "worktree", "add", "-q", "-b", "agent-one", str(tree))
    return work


class TestTheGuardBudget:
    def test_an_idle_host_keeps_the_base(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _host(monkeypatch, _IDLE)
        assert branch_stop_gate.stop_guard_budget() == Timeout.GIT_STOP_GUARD_BUDGET

    def test_a_loaded_host_lengthens_it_to_a_ceiling_under_the_chain_deadline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, _LOADED)
        budget = branch_stop_gate.stop_guard_budget()
        assert budget > Timeout.GIT_STOP_GUARD_BUDGET
        assert budget == Timeout.GIT_STOP_GUARD_BUDGET_MAX
        assert budget < Timeout.CHAIN_DEADLINE_DEFAULT

    def test_the_stop_decision_hands_the_scaled_budget_to_the_guard(
        self, clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, _LOADED)
        seen: list[object] = []
        real: Callable[..., Any] = branch_stop_gate.judge_stop

        def spy(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("budget"))
            return real(*args, **kwargs)

        monkeypatch.setattr(branch_stop_gate, "judge_stop", spy)
        untracked = tmp_path / "untracked"
        untracked.mkdir()
        branch_stop_gate.decide_stop(
            clone,
            BranchesConfig(),
            untracked,
            session_id="s",
            agent_id=None,
            handoff=False,
            now=1_000_000.0,
        )
        assert seen == [Timeout.GIT_STOP_GUARD_BUDGET_MAX]


class TestTheWorktreeLineBudget:
    @staticmethod
    def _budget_used(clone: Path, monkeypatch: pytest.MonkeyPatch) -> float:
        seen: list[float] = []

        def spy(_repo: Path, _config: BranchesConfig, *, budget_seconds: float) -> list[str]:
            seen.append(budget_seconds)
            return []

        monkeypatch.setattr(worktree_judging, "worktree_summary_lines", spy)
        branch_stop_gate._worktree_context(clone, BranchesConfig(), {}, now=1.0)
        assert len(seen) == 1
        return seen[0]

    def test_an_idle_host_keeps_the_base(
        self, clone: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, _IDLE)
        assert self._budget_used(clone, monkeypatch) == Timeout.STOP_WORKTREE_LINE_BUDGET

    def test_a_loaded_host_lengthens_it_to_its_ceiling(
        self, clone: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, _LOADED)
        budget = self._budget_used(clone, monkeypatch)
        assert budget == Timeout.STOP_WORKTREE_LINE_BUDGET_MAX
        assert budget > Timeout.STOP_WORKTREE_LINE_BUDGET


_BUDGET = 10.0
_PAST_DEADLINE = 1_000.0


class _Clock:
    """A test clock: it stands still until a fake git call moves it past the deadline."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _remote_fails(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock, *, code: int, spends_the_budget: bool
) -> None:
    """``ls-remote`` fails with ``code``; when it ``spends_the_budget`` the deadline cut it."""
    real: Callable[..., Any] = decision_module.run_git

    def failing(repo: Path, *args: str, **kwargs: Any) -> Any:
        if "ls-remote" in args:
            if spends_the_budget:
                clock.now = _PAST_DEADLINE
            return subprocess.CompletedProcess(args, code, "", "unreadable")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(decision_module, "run_git", failing)


def _later_reads_spend_the_budget(clock: _Clock) -> Callable[..., Any]:
    """A ``run_fn`` that moves the clock past the deadline on the first per-worktree read."""

    def run(cwd: Path, *args: str, **kwargs: Any) -> Any:
        if "status" in args:
            clock.now = _PAST_DEADLINE
        return run_git(cwd, *args, **kwargs)

    return run


def _elsewhere() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def _unread_line(clone: Path, clock: _Clock, run_fn: Callable[..., Any] = run_git) -> str:
    lines = worktree_judging.worktree_summary_lines(
        clone,
        BranchesConfig(default="main"),
        budget_seconds=_BUDGET,
        process_cwds_fn=_elsewhere,
        run_fn=run_fn,
        clock=clock,
    )
    unread = [line for line in lines if "remote unread" in line]
    assert len(unread) == 1
    return unread[0]


def test_a_listing_cut_short_by_the_line_budget_names_the_budget_not_the_remote(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    _remote_fails(monkeypatch, clock, code=GIT_TIMED_OUT, spends_the_budget=True)
    line = _unread_line(clone, clock)
    assert f"{_BUDGET:g}s time budget" in line
    assert "failed or timed out" not in line


def test_a_remote_that_fails_inside_the_budget_is_still_blamed_on_the_remote(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    _remote_fails(monkeypatch, clock, code=128, spends_the_budget=False)
    assert "failed or timed out" in _unread_line(clone, clock)


def test_a_fast_remote_failure_keeps_the_blame_when_later_reads_run_out_of_time(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is incomplete, but the remote had already answered with a failure."""
    clock = _Clock()
    _remote_fails(monkeypatch, clock, code=128, spends_the_budget=False)
    reading = worktree_judging.collect_verdicts(
        clone,
        BranchesConfig(default="main"),
        budget_seconds=_BUDGET,
        run_fn=_later_reads_spend_the_budget(clock),
        process_cwds_fn=_elsewhere,
        clock=clock,
    )
    assert reading.incomplete
    assert reading.remote_unread
    assert not reading.remote_out_of_time
    clock.now = 0.0
    line = _unread_line(clone, clock, _later_reads_spend_the_budget(clock))
    assert "failed or timed out" in line
    assert "time budget" not in line
