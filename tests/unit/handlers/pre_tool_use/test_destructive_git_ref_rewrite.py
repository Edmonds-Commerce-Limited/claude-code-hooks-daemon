"""destructive_git refuses a typed ledger-ref rewrite and a destructive branch reset."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """main = base; x = base + one commit."""
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "switch", "-q", "-c", "x")
    _git(work, "commit", "-q", "--allow-empty", "-m", "only-on-x")
    _git(work, "switch", "-q", "main")
    return work


def _handler_result(command: str, cwd: Path) -> tuple[bool, Decision | None, str | None, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = DestructiveGitHandler()
    if not handler.matches(hook_input):
        return False, None, None, ""
    result = handler.handle(hook_input)
    return True, result.decision, result.rule, result.reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref -d refs/hooks-daemon/active-wip",
        "git branch -f x main",
        "git switch -C x main",
        "git checkout -B x main",
        "git update-ref refs/heads/x main",
    ],
)
def test_refused_under_the_ref_rewrite_rule(repo: Path, command: str) -> None:
    matched, decision, rule, _ = _handler_result(command, repo)
    assert matched is True
    assert decision == Decision.DENY
    assert rule == RuleID.GIT_REF_REWRITE


@pytest.mark.parametrize("command", ["git branch -f new-one main", "git switch -C new-one main"])
def test_a_new_branch_is_not_matched(repo: Path, command: str) -> None:
    matched, _, _, _ = _handler_result(command, repo)
    assert matched is False
