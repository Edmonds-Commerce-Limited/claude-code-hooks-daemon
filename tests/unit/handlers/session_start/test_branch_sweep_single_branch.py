"""branch_sweep in single-branch mode (Plan 00654 Task 3.2)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMode, BranchWipConfig
from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_creation import LABELS_RELATIVE_PATH
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.single_branch import EPHEMERAL_EXPIRED_FIX
from claude_code_hooks_daemon.handlers.session_start.branch_sweep import BranchSweepHandler

_ROOT = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.ProjectContext.project_root"
_LONG_AGO = 1_000.0


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _unlanded(repo: Path, name: str) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}").strip()
    tip = _git(repo, "commit-tree", tree, "-p", "main", "-m", name).strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)


def _ephemeral(repo: Path, name: str, *, created: float) -> None:
    _unlanded(repo, name)
    write_creator(repo, name, identity("s", None), WORKTREE_CREATE_ROUTE, now=created)


def _handler(mode: BranchMode) -> BranchSweepHandler:
    handler = BranchSweepHandler()
    handler._branches = BranchesConfig(
        mode=mode,
        default="main",
        ephemeral_ttl_hours=2,
        wip=BranchWipConfig(cap=1, mode="block", creation_grace=0),
    )
    return handler


def _run(handler: BranchSweepHandler, repo: Path) -> list[str]:
    hook_input: dict[str, Any] = {HookInputField.HOOK_EVENT_NAME: "SessionStart"}
    with patch(_ROOT, return_value=repo):
        result = handler.handle(hook_input)
    assert result.decision == Decision.ALLOW
    return list(result.context)


class TestSingleBranchMode:
    def test_only_the_default_branch_is_silent(self, repo: Path) -> None:
        assert _run(_handler("single-branch"), repo) == []

    def test_a_named_branch_is_a_violation(self, repo: Path) -> None:
        _unlanded(repo, "feature")
        text = "\n".join(_run(_handler("single-branch"), repo))
        assert "feature" in text
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE in text
        assert "commit on the default branch" in text

    def test_an_expired_ephemeral_branch_names_the_land_or_evacuate_fix(self, repo: Path) -> None:
        _ephemeral(repo, "agent-old", created=_LONG_AGO)
        text = "\n".join(_run(_handler("single-branch"), repo))
        assert "agent-old" in text
        assert RuleID.BRANCH_EPHEMERAL_EXPIRED in text
        assert EPHEMERAL_EXPIRED_FIX in text
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE not in text

    def test_a_live_ephemeral_branch_is_silent(self, repo: Path) -> None:
        import time

        _ephemeral(repo, "agent-new", created=time.time())
        assert _run(_handler("single-branch"), repo) == []

    def test_no_pool_or_cap_lines_past_the_cap(self, repo: Path) -> None:
        for name in ("a", "b", "c"):
            _unlanded(repo, name)
        text = "\n".join(_run(_handler("single-branch"), repo))
        assert "BRANCH POOL" not in text
        assert "Open work" not in text
        assert RuleID.BRANCH_WIP_CAP not in text

    def test_no_labels_snapshot_is_written(self, repo: Path) -> None:
        _unlanded(repo, "feature")
        _run(_handler("single-branch"), repo)
        assert not (repo / LABELS_RELATIVE_PATH).exists()


class TestFeatureBranchModeUnchanged:
    def test_a_named_branch_is_no_violation(self, repo: Path) -> None:
        _unlanded(repo, "feature")
        text = "\n".join(_run(_handler("feature-branch"), repo))
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE not in text

    def test_an_expired_ephemeral_record_is_not_reported(self, repo: Path) -> None:
        _ephemeral(repo, "agent-old", created=_LONG_AGO)
        text = "\n".join(_run(_handler("feature-branch"), repo))
        assert RuleID.BRANCH_EPHEMERAL_EXPIRED not in text


class TestDocs:
    def test_claude_md_states_the_single_branch_report(self) -> None:
        text = BranchSweepHandler().get_claude_md() or ""
        assert "single-branch" in text
