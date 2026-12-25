"""The count of done worktrees runs last and has one limit for all of them (GitHub #1142).

It judges every linked worktree, with a walk of its files, only to name a number in a message.
Expired scratch must not wait for it, and many worktrees must not keep a thread busy for minutes.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import whole_worktree_reap
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult
from claude_code_hooks_daemon.core.whole_worktree_reap import (
    COUNT_WALK_BUDGET_SECONDS,
    WholeReap,
    count_reapable,
)
from tests.support.done_worktree import (
    LATER,
    add_done_worktree,
    git_environment,
    make_repo,
)

CONFIG = BranchesConfig(default="main")


class _Clock:
    """A monotonic clock that moves only when a worktree is judged."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_the_count_runs_after_every_step_that_removes(tmp_path: Path) -> None:
    steps: list[str] = []

    def step(name: str, answer: Any) -> Any:
        steps.append(name)
        return answer

    runner = HygieneRunner(
        sweep=lambda repo, config: step("sweep", HandoverRemoval()),
        owner=lambda repo, config, session: step("owner", HandoverRemoval()),
        scratch=lambda repo, session: step("scratch", TtlRunResult()),
        prune=lambda repo: step("prune", ()),
        record=lambda repo: step("record", None),
        reapable=lambda repo, config, skip: step("count", 1),
        start=lambda job: job(),
        clock=lambda: 0.0,
    )
    runner.kick(tmp_path, CONFIG)

    assert steps[-1] == "count"
    assert set(steps) == {"sweep", "owner", "record", "scratch", "prune", "count"}
    report = runner.take_report(tmp_path)
    assert report is not None
    assert "1 done worktree" in report


class TestTheLimitOfTheWholeCount:
    @pytest.fixture
    def repo(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        git_environment(monkeypatch, tmp_path)
        repo = make_repo(tmp_path)
        for number in range(4):
            add_done_worktree(repo, f"agent-done-{number}")
        return repo

    def _count(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, *, seconds_each: float
    ) -> tuple[int, list[float]]:
        """The count, and the walk limit each judged worktree was given."""
        clock = _Clock()
        limits: list[float] = []
        judge = WholeReap._judge

        def slow(reap: WholeReap, *args: Any, **kwargs: Any) -> Any:
            limits.append(reap.walk_budget_seconds())
            verdict = judge(reap, *args, **kwargs)
            clock.now += seconds_each
            return verdict

        monkeypatch.setattr(WholeReap, "_judge", slow)
        found = count_reapable(repo, CONFIG, now_fn=lambda: time.time() + LATER, clock=clock)
        return found, limits

    def test_a_quick_count_sees_every_worktree(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        found, limits = self._count(repo, monkeypatch, seconds_each=0.0)

        assert found == 4
        assert limits == [COUNT_WALK_BUDGET_SECONDS] * 4

    def test_a_slow_count_stops_and_says_what_it_found(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(whole_worktree_reap, "COUNT_BUDGET_SECONDS", 10.0)
        found, limits = self._count(repo, monkeypatch, seconds_each=6.0)

        assert found == 2
        assert limits == [COUNT_WALK_BUDGET_SECONDS, 4.0]
