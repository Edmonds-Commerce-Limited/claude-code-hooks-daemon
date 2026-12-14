"""A typed plain ``git branch -d`` is judged against the standard keep rules.

The ledger, the protected names and an unmerged release or integration line are kept
whatever git's own merged-into-HEAD check says. An ordinary merged branch stays allowed.
Real throwaway repositories and a real bare remote.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", name)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "work"
    _git(tmp_path, "init", "-b", "main", str(repo))
    _git(repo, "remote", "add", "origin", str(remote))
    _commit(repo, "base")
    _git(repo, "push", "-u", "origin", "main")
    return repo


def _decide(command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = DestructiveGitHandler()
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize("flag", ["-d", "--delete"])
def test_a_ledgered_branch_is_denied_with_the_ledger_reason(work: Path, flag: str) -> None:
    _git(work, "branch", "feature-x")
    add_active_wip(work, "feature-x", "seat", "keep it")
    decision, reason = _decide(f"git branch {flag} feature-x", work)
    assert decision == Decision.DENY
    assert "active wip" in reason


def test_a_protected_name_is_denied(work: Path) -> None:
    _git(work, "branch", "develop")
    decision, reason = _decide("git branch -d develop", work)
    assert decision == Decision.DENY
    assert "protected" in reason


def test_an_unmerged_release_line_is_denied(work: Path) -> None:
    _git(work, "checkout", "-b", "release/1")
    _commit(work, "rel")
    _git(work, "checkout", "main")
    _git(work, "merge", "--no-ff", "-m", "into head", "release/1")
    # Merged into HEAD (so git's own check passes) but the default's tracking ref lacks it.
    decision, reason = _decide("git branch -d release/1", work)
    assert decision == Decision.DENY
    assert "release" in reason


def test_an_ordinary_merged_branch_is_allowed(work: Path) -> None:
    _git(work, "branch", "feature-y")
    decision, _ = _decide("git branch -d feature-y", work)
    assert decision == Decision.ALLOW
