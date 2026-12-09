"""WorktreeCreate in single-branch mode (Plan 00654 Task 2.3)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMode, BranchWipConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.single_branch import ephemeral_branches
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)

_LONG_AGO = 1_000.0


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t.t")
    _git(root, "config", "user.name", "t")
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text("version: '2.0'\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _handler(mode: BranchMode) -> WorktreeCreateHandler:
    handler = WorktreeCreateHandler()
    handler._branches = BranchesConfig(
        mode=mode,
        default="main",
        ephemeral_ttl_hours=2,
        wip=BranchWipConfig(cap=1, mode="block", creation_grace=0),
    )
    return handler


def _input(repo: Path) -> dict[str, str]:
    return {"cwd": str(repo), "name": "helper", "prompt_id": "p", "session_id": "s"}


def _unlanded(repo: Path, name: str) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}").strip()
    tip = _git(repo, "commit-tree", tree, "-p", "main", "-m", name).strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)


class TestSingleBranchWorktreeCreate:
    def test_creates_and_records_the_branch_as_ephemeral_past_the_pool_cap(
        self, repo: Path
    ) -> None:
        _unlanded(repo, "one")
        _unlanded(repo, "two")
        result = _handler("single-branch").handle(_input(repo))
        assert result.worktree_path is not None
        assert Path(result.worktree_path).is_dir()
        assert len(ephemeral_branches(repo)) == 1

    def test_an_expired_unlanded_ephemeral_branch_refuses_the_next(self, repo: Path) -> None:
        _unlanded(repo, "agent-old")
        write_creator(repo, "agent-old", identity("s", None), WORKTREE_CREATE_ROUTE, now=_LONG_AGO)
        result = _handler("single-branch").handle(_input(repo))
        assert result.decision == Decision.DENY
        assert result.worktree_path is None
        assert result.reason is not None
        assert "agent-old" in result.reason
        assert RuleID.BRANCH_EPHEMERAL_EXPIRED in result.reason
        assert result.rule == RuleID.BRANCH_EPHEMERAL_EXPIRED
        assert [branch.name for branch in ephemeral_branches(repo)] == ["agent-old"]

    def test_feature_branch_mode_still_applies_the_pool_cap(self, repo: Path) -> None:
        _unlanded(repo, "one")
        _unlanded(repo, "two")
        result = _handler("feature-branch").handle(_input(repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert RuleID.BRANCH_WIP_CAP in result.reason
