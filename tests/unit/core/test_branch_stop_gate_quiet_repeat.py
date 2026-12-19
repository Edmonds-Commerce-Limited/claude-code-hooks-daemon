"""#391: an unchanged branch state says nothing at a second Stop; a change says it once.

The owner's acceptance test: on a seat with open branches and nothing changing,
a second Stop adds no branch characters, and a new branch or a pool change
shows once. Only advisory text is held back; a blocking reason never is.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import TOUCHED_KEY
from claude_code_hooks_daemon.core.branch_stop_gate import StopDecision, decide_stop
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck
from tests.support.git_fixtures import content_tree

SESSION = "sess-quiet-repeat"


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


def _pushed_branch(repo: Path, name: str, *, touched_by: str = SESSION) -> None:
    _git(repo, "branch", name, "main")
    tree = content_tree(repo, _git(repo, "rev-parse", f"{name}^{{tree}}").strip())
    parent = _git(repo, "rev-parse", name).strip()
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", name).strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", name)
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{touched_by}:")


def _config(**sections: Any) -> BranchesConfig:
    return BranchesConfig.model_validate(sections)


def _decide(
    repo: Path, untracked: Path, config: BranchesConfig, *, session: str = SESSION
) -> StopDecision:
    return decide_stop(
        repo,
        config,
        untracked,
        session_id=session,
        agent_id=None,
        handoff=False,
        now=1_000_000.0,
    )


def _branch_chars(decision: StopDecision) -> int:
    return sum(len(line) for line in decision.context if "Branch" in line or "BRANCH" in line)


WARN_OVER_CAP = {"wip": {"cap": 1, "creation_grace": 0, "mode": "warn"}}


class TestQuietRepeat:
    def test_a_second_stop_with_nothing_changed_adds_no_branch_text(
        self, repo: Path, untracked: Path
    ) -> None:
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(**WARN_OVER_CAP)
        first = _decide(repo, untracked, config)
        assert _branch_chars(first) > 0
        assert any(StopCheck.OVER_CAP.value in line for line in first.context)
        assert any("BRANCH POOL" in line for line in first.context)
        second = _decide(repo, untracked, config)
        assert _branch_chars(second) == 0

    def test_a_new_branch_is_said_once(self, repo: Path, untracked: Path) -> None:
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(**WARN_OVER_CAP)
        _decide(repo, untracked, config)
        _pushed_branch(repo, "work-c")
        changed = _decide(repo, untracked, config)
        assert any("work-c" in line for line in changed.context)
        again = _decide(repo, untracked, config)
        assert _branch_chars(again) == 0

    def test_another_seats_branch_at_the_same_level_adds_nothing(
        self, repo: Path, untracked: Path
    ) -> None:
        """#922 review: the ladder's text carries the pool count, so keying the record on
        it re-said the whole Stop set whenever any seat opened a branch. The record keys
        on the ladder LEVEL: a count change within one level says nothing."""
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(**WARN_OVER_CAP)
        first = _decide(repo, untracked, config)
        assert any("BRANCH POOL" in line for line in first.context)
        _pushed_branch(repo, "theirs", touched_by="sess-other")
        second = _decide(repo, untracked, config)
        assert _branch_chars(second) == 0

    def test_another_session_is_told_on_its_own_first_stop(
        self, repo: Path, untracked: Path
    ) -> None:
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(**WARN_OVER_CAP)
        _decide(repo, untracked, config)
        other = _decide(repo, untracked, config, session="sess-other")
        assert _branch_chars(other) > 0

    def test_a_kept_branch_is_never_named_in_the_advice(
        self, repo: Path, untracked: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The owner's rule: a branch proven to need keeping causes no stop noise.

        It still counts as open work (D7); it is only no longer named.
        """
        from claude_code_hooks_daemon.core import branch_stop_gate

        monkeypatch.setattr(
            branch_stop_gate, "kept_branch_names", lambda *_a, **_k: frozenset({"work-a"})
        )
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        decision = _decide(repo, untracked, _config(**WARN_OVER_CAP))
        advice = [line for line in decision.context if line.startswith("Branch")]
        assert any("work-b" in line for line in advice)
        assert not any("work-a" in line for line in advice)

    def test_a_blocked_branch_is_never_named_in_the_advice(
        self, repo: Path, untracked: Path
    ) -> None:
        """#922 review: a `branch-block` record takes the branch out of the open pool, so
        the over-cap advice names only the open branches, never the blocked one."""
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        _pushed_branch(repo, "work-c")
        _git(repo, "config", "branch.work-a.hooksDaemonBlockedOn", "branch:work-c")
        _git(repo, "config", "branch.work-a.hooksDaemonBlockedAt", "999000")
        decision = _decide(repo, untracked, _config(**WARN_OVER_CAP))
        advice = [line for line in decision.context if line.startswith("Branch")]
        assert any("work-b" in line for line in advice)
        assert not any("work-a" in line for line in advice)

    def test_a_blocking_reason_is_never_held_back(self, repo: Path, untracked: Path) -> None:
        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(wip={"cap": 1, "creation_grace": 0, "mode": "block"})
        first = _decide(repo, untracked, config)
        second = _decide(repo, untracked, config)
        assert first.reason is not None
        assert second.reason is not None
        assert StopCheck.OVER_CAP.value in second.reason


class TestPrincipleOncePerSession:
    """Plan 00668 Task 2.2: the limit paragraph is given once per session; later blocks
    cite the rule ID and where to read it in full."""

    def test_the_second_block_cites_the_rule_instead_of_the_paragraph(
        self, repo: Path, untracked: Path
    ) -> None:
        from claude_code_hooks_daemon.constants.branch_guard import (
            BRANCH_LIMIT_PRINCIPLE,
            VALID_ROUTES,
        )
        from claude_code_hooks_daemon.constants.rule_ids import RuleID

        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        config = _config(wip={"cap": 1, "creation_grace": 0, "mode": "block"})
        first = _decide(repo, untracked, config)
        second = _decide(repo, untracked, config)
        assert first.reason is not None and second.reason is not None
        assert BRANCH_LIMIT_PRINCIPLE in first.reason
        assert BRANCH_LIMIT_PRINCIPLE not in second.reason
        assert RuleID.BRANCH_STOP_GUARD in second.reason
        # The routes are what the agent acts on: a later block shortens the prose, never them.
        assert VALID_ROUTES in second.reason
        assert len(second.reason) < len(first.reason)

    def test_another_session_gets_the_paragraph_on_its_own_first_block(
        self, repo: Path, untracked: Path
    ) -> None:
        from claude_code_hooks_daemon.constants.branch_guard import BRANCH_LIMIT_PRINCIPLE

        _pushed_branch(repo, "work-a")
        _pushed_branch(repo, "work-b")
        for name in ("work-a", "work-b"):
            _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", "sess-other:")
        config = _config(wip={"cap": 1, "creation_grace": 0, "mode": "block"})
        _decide(repo, untracked, config)
        other = _decide(repo, untracked, config, session="sess-other")
        assert other.reason is not None
        assert BRANCH_LIMIT_PRINCIPLE in other.reason
