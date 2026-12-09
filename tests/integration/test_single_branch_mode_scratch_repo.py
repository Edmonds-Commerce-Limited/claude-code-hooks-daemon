"""Single-branch mode end to end in a scratch repository (Plan 00654 Task 4.2).

The config is written as a client project writes it, loaded through
``Config.load`` and handed to the handler registry, so the ``branches:`` block
reaches each handler the way the daemon wires it. The repository has a bare
``origin``, so a push of the default branch is a real one.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import HandlerID
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.router import EventRouter
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.human_approval_check import classify_acts
from claude_code_hooks_daemon.handlers.registry import HandlerRegistry
from claude_code_hooks_daemon.utils.human_approval import ActClass

_CONFIG = """version: "1.0"
branches:
  mode: single-branch
  default: main
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "notes"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "remote", "add", "origin", str(remote))
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text(_CONFIG)
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    return root


@pytest.fixture
def config(repo: Path) -> Config:
    return Config.load(repo / ".claude" / "hooks-daemon.yaml")


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_the_loaded_config_is_single_branch(config: Config) -> None:
    assert config.branches.is_single_branch


def test_a_registered_creation_guard_refuses_a_named_branch(repo: Path, config: Config) -> None:
    router = EventRouter()
    registry = HandlerRegistry()
    registry.discover()
    registry.register_all(router, workspace_root=repo, branches=config.branches)
    guard = router.get_chain(EventType.PRE_TOOL_USE).get(
        HandlerID.BRANCH_CREATION_GUARD.display_name
    )
    assert isinstance(guard, BranchCreationGuardHandler)
    assert guard._branches.is_single_branch
    guard._project_root_override = repo
    result = guard.handle(_bash("git switch -c topic", repo))
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert RuleID.BRANCH_SINGLE_BRANCH_MODE in result.reason


def test_commit_and_push_of_the_default_branch_is_no_approval_act(
    repo: Path, config: Config
) -> None:
    (repo / "note.md").write_text("a note\n")
    _git(repo, "add", "note.md")
    _git(repo, "commit", "-q", "-m", "note")
    command = "git commit -m 'note' && git push"
    assert ActClass.PUSH not in classify_acts(command, repo, config.branches)
    _git(repo, "push", "-q")
    assert _git(repo, "rev-parse", "origin/main") == _git(repo, "rev-parse", "main")


def test_another_branch_push_is_still_an_act(repo: Path, config: Config) -> None:
    assert ActClass.PUSH in classify_acts("git push origin topic", repo, config.branches)
