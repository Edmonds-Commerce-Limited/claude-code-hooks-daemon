"""R6 exit: an over-cap stop passes when every over-cap branch is cited by a waiting question.

Plan 00656 Task 2.6. The exit only loosens: an unknown reading (``None``) is exactly
today's behaviour, and no finding other than OVER_CAP is ever dropped.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import TOUCHED_KEY
from claude_code_hooks_daemon.core.branch_stop_gate import (
    MAX_STOP_BLOCKS,
    StopDecision,
    branch_cited,
    decide_stop,
)
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck
from tests.support.git_fixtures import content_tree

SESSION = "sess-cited"


class TestBranchCited:
    @pytest.mark.parametrize(
        "headline",
        [
            "plan-1",
            "Release plan-1 now",
            "Release `plan-1`?",
            'Merge "plan-1" or not',
            "Merge 'plan-1' or not",
            "branches (plan-1, plan-2)",
            "is it plan-1?",
            "land plan-1.",
            "plan-1: ok",
            "plan-1",
        ],
    )
    def test_whole_token_matches(self, headline: str) -> None:
        assert branch_cited("plan-1", headline)

    @pytest.mark.parametrize(
        "headline",
        [
            "plan-10",
            "the plan-10 branch",
            "xplan-1",
            "my-plan-1",
            "plan-1-extra",
            "origin/plan-1",
            "plan-1/sub",
            "plan-1_x",
            "plan-1.x",
            "plan_1",
            "",
        ],
    )
    def test_partial_token_does_not_match(self, headline: str) -> None:
        assert not branch_cited("plan-1", headline)

    def test_a_branch_with_a_slash_matches_whole(self) -> None:
        assert branch_cited("feat/x-1", "ship `feat/x-1` please")
        assert not branch_cited("feat/x-1", "ship feat/x-10 please")

    def test_an_empty_name_never_matches(self) -> None:
        assert not branch_cited("", "anything")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


@pytest.fixture
def untracked(tmp_path: Path) -> Path:
    path = tmp_path / "untracked"
    path.mkdir()
    return path


def _pushed_branch(repo: Path, name: str) -> None:
    _git(repo, "branch", name, "main")
    tree = content_tree(repo, _git(repo, "rev-parse", f"{name}^{{tree}}").strip())
    parent = _git(repo, "rev-parse", name).strip()
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", name).strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", name)
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:")


def _config() -> BranchesConfig:
    sections: dict[str, Any] = {"wip": {"cap": 1, "creation_grace": 0, "mode": "block"}}
    return BranchesConfig.model_validate(sections)


class _Headlines:
    def __init__(self, headlines: tuple[str, ...] | None) -> None:
        self.headlines = headlines
        self.calls = 0

    def __call__(self) -> tuple[str, ...] | None:
        self.calls += 1
        return self.headlines


def _decide(repo: Path, untracked: Path, headlines: _Headlines | None) -> StopDecision:
    return decide_stop(
        repo,
        _config(),
        untracked,
        session_id=SESSION,
        agent_id=None,
        handoff=False,
        now=1_000_000.0,
        waiting_headlines=headlines,
    )


@pytest.fixture
def over_cap(repo: Path) -> None:
    _pushed_branch(repo, "work-a")
    _pushed_branch(repo, "work-b")


class TestOverCapExit:
    def test_all_over_cap_branches_cited_lets_the_stop_through(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        decision = _decide(repo, untracked, _Headlines(("Land `work-a` and work-b?",)))
        assert decision.reason is None

    def test_cited_across_separate_questions_lets_the_stop_through(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        decision = _decide(repo, untracked, _Headlines(("park work-a?", "park work-b?")))
        assert decision.reason is None

    def test_partly_cited_still_blocks(self, repo: Path, untracked: Path, over_cap: None) -> None:
        decision = _decide(repo, untracked, _Headlines(("Land work-a?",)))
        assert decision.reason is not None
        assert StopCheck.OVER_CAP.value in decision.reason

    def test_a_longer_branch_name_in_the_headline_does_not_cite(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        decision = _decide(repo, untracked, _Headlines(("work-a-2 and work-b-2",)))
        assert decision.reason is not None

    def test_no_waiting_question_blocks(self, repo: Path, untracked: Path, over_cap: None) -> None:
        assert _decide(repo, untracked, _Headlines(())).reason is not None

    def test_an_unknown_reading_behaves_exactly_as_today(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        # Each decision gets its own state directory: the block count is per state.
        fresh = untracked.parent / "untracked-fresh"
        fresh.mkdir()
        with_unknown = _decide(repo, untracked, _Headlines(None))
        without = _decide(repo, fresh, None)
        assert with_unknown.reason is not None
        assert with_unknown.reason == without.reason

    def test_a_failing_reading_keeps_the_stop_blocked(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        def boom() -> tuple[str, ...]:
            raise RuntimeError("teamchat down")

        decision = decide_stop(
            repo,
            _config(),
            untracked,
            session_id=SESSION,
            agent_id=None,
            handoff=False,
            now=1_000_000.0,
            waiting_headlines=boom,
        )
        assert decision.reason is not None
        assert StopCheck.OVER_CAP.value in decision.reason

    def test_the_bus_is_not_consulted_when_nothing_is_over_cap(
        self, repo: Path, untracked: Path
    ) -> None:
        _pushed_branch(repo, "work-a")
        headlines = _Headlines(("work-a",))
        assert _decide(repo, untracked, headlines).reason is None
        assert headlines.calls == 0

    def test_warn_mode_never_reads_the_bus(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        headlines = _Headlines(("work-a work-b",))
        sections: dict[str, Any] = {
            "wip": {"cap": 1, "creation_grace": 0, "mode": "block"},
            "stop_guard": {"mode": "warn"},
        }
        decide_stop(
            repo,
            BranchesConfig.model_validate(sections),
            untracked,
            session_id=SESSION,
            agent_id=None,
            handoff=False,
            now=1_000_000.0,
            waiting_headlines=headlines,
        )
        assert headlines.calls == 0

    def test_the_bus_is_not_read_once_the_guard_has_given_way(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        for _ in range(MAX_STOP_BLOCKS):
            assert _decide(repo, untracked, _Headlines(())).reason is not None
        headlines = _Headlines(("work-a work-b",))
        assert _decide(repo, untracked, headlines).reason is None
        assert headlines.calls == 0

    def test_a_non_over_cap_finding_still_blocks_when_over_cap_is_cited(
        self, repo: Path, untracked: Path, over_cap: None
    ) -> None:
        tip = _git(repo, "rev-parse", "work-a").strip()
        tree = content_tree(repo, _git(repo, "rev-parse", f"{tip}^{{tree}}").strip())
        local = _git(repo, "commit-tree", tree, "-p", tip, "-m", "unpushed").strip()
        _git(repo, "update-ref", "refs/heads/work-a", local)
        decision = _decide(repo, untracked, _Headlines(("work-a and work-b",)))
        assert decision.reason is not None
        assert StopCheck.UNPUSHED.value in decision.reason
        assert StopCheck.OVER_CAP.value not in decision.reason
