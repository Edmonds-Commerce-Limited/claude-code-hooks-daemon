"""WorktreeCreate in ``branches.mode: single-branch`` (Plan 00654 Task 2.3).

The sub-agent worktree branch is recorded as ephemeral (the creator record,
route ``worktree_create``, with its creation time). A new one is refused while
an earlier ephemeral branch is past ``branches.ephemeral_ttl_hours`` and has
not landed on the default branch. The pool caps do not apply in this mode.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Literal

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_records import WORKTREE_CREATE_ROUTE, write_creator
from claude_code_hooks_daemon.core.ephemeral_branches import ephemeral_branches
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)

HOUR = 3600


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
    (root / "README.md").write_text("hi\n", encoding="utf-8")
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text("version: '2.0'\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _handler(
    *, mode: Literal["feature-branch", "single-branch"] = "single-branch", cap: int = 1
) -> WorktreeCreateHandler:
    handler = WorktreeCreateHandler()
    handler._branches = BranchesConfig(
        mode=mode,
        default="main",
        ephemeral_ttl_hours=24,
        wip=BranchWipConfig(cap=cap, mode="block", creation_grace=0),
    )
    return handler


def _input(repo: Path, name: str) -> dict[str, str]:
    return {"cwd": str(repo), "name": name, "prompt_id": "p", "session_id": "s"}


def _old_unlanded(repo: Path, name: str, *, age_hours: float) -> None:
    _git(repo, "branch", name)
    write_creator(repo, name, "s:", WORKTREE_CREATE_ROUTE, now=time.time() - age_hours * HOUR)
    _git(repo, "switch", "-q", name)
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"work on {name}")
    _git(repo, "switch", "-q", "main")


class TestSingleBranchMode:
    def test_creation_records_an_ephemeral_branch(self, repo: Path) -> None:
        result = _handler().handle(_input(repo, "first"))
        assert result.worktree_path is not None
        assert len(ephemeral_branches(repo)) == 1

    def test_pool_caps_do_not_apply(self, repo: Path) -> None:
        _git(repo, "branch", "legacy-one")
        _git(repo, "branch", "legacy-two")
        result = _handler(cap=1).handle(_input(repo, "first"))
        assert result.worktree_path is not None

    def test_an_expired_unlanded_branch_refuses_the_next(self, repo: Path) -> None:
        _old_unlanded(repo, "agent-old", age_hours=30)
        result = _handler().handle(_input(repo, "next"))
        assert result.decision == Decision.DENY
        assert result.worktree_path is None
        assert result.rule == RuleID.BRANCH_SINGLE_BRANCH_MODE
        assert result.reason is not None
        assert "agent-old" in result.reason
        assert "land" in result.reason

    def test_an_unlanded_branch_inside_its_ttl_does_not_refuse(self, repo: Path) -> None:
        _old_unlanded(repo, "agent-young", age_hours=2)
        result = _handler().handle(_input(repo, "next"))
        assert result.worktree_path is not None


class TestFeatureBranchModeUnchanged:
    def test_an_expired_unlanded_ephemeral_branch_is_not_judged(self, repo: Path) -> None:
        _old_unlanded(repo, "agent-old", age_hours=30)
        result = _handler(mode="feature-branch", cap=5).handle(_input(repo, "next"))
        assert result.worktree_path is not None
