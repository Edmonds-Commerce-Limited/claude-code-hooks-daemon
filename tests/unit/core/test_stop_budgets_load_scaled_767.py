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
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import claude_code_hooks_daemon.core.branch_delete_decision as decision_module
from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_stop_gate, worktree_judging
from claude_code_hooks_daemon.utils import load_scaling
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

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


def _slow_remote(monkeypatch: pytest.MonkeyPatch, *, seconds: float) -> None:
    """``ls-remote`` takes ``seconds`` and then reports a timeout, as git_deadline cuts it."""
    real: Callable[..., Any] = decision_module.run_git

    def slow(repo: Path, *args: str, **kwargs: Any) -> Any:
        if "ls-remote" in args:
            time.sleep(seconds)
            return subprocess.CompletedProcess(args, GIT_TIMED_OUT, "", "deadline")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(decision_module, "run_git", slow)


def _elsewhere() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def test_a_listing_cut_short_by_the_line_budget_names_the_budget_not_the_remote(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _slow_remote(monkeypatch, seconds=0.6)
    lines = worktree_judging.worktree_summary_lines(
        clone, BranchesConfig(default="main"), budget_seconds=0.5, process_cwds_fn=_elsewhere
    )
    unread = [line for line in lines if "remote unread" in line]
    assert len(unread) == 1
    assert "0.5s time budget" in unread[0]
    assert "failed or timed out" not in unread[0]


def test_a_remote_that_fails_inside_the_budget_is_still_blamed_on_the_remote(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _slow_remote(monkeypatch, seconds=0.0)
    lines = worktree_judging.worktree_summary_lines(
        clone, BranchesConfig(default="main"), budget_seconds=60.0, process_cwds_fn=_elsewhere
    )
    unread = [line for line in lines if "remote unread" in line]
    assert len(unread) == 1
    assert "failed or timed out" in unread[0]
