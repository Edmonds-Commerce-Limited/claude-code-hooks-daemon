"""The creation guard lets a rescue through, in feature-branch and single-branch mode (#821)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=git_setup_timeout()
    )
    return done.stdout.strip()


@pytest.fixture
def lost(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.txt").write_text("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-q", "-m", "base")
    for name in ("one", "two"):
        git(repo, "switch", "-q", "-c", name, "main")
        (repo / f"{name}.txt").write_text(name)
        git(repo, "add", f"{name}.txt")
        git(repo, "commit", "-q", "-m", name)
        git(repo, "switch", "-q", "main")
    tree = tmp_path / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    (tree / "w.txt").write_text("w")
    git(tree, "add", "w.txt")
    git(tree, "commit", "-q", "-m", "work")
    sha = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", "main")
    return repo, tree, sha


def _guard(repo: Path, **fields: Any) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        default="main", wip=BranchWipConfig(cap=1, creation_grace=0), **fields
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_a_full_open_pool_refuses_a_plain_creation(lost: tuple[Path, Path, str]) -> None:
    repo, tree, _ = lost
    assert _guard(repo).handle(_bash("git switch -c feat", tree)).decision == Decision.DENY


def test_a_full_open_pool_lets_a_rescue_through_and_records_it(
    lost: tuple[Path, Path, str],
) -> None:
    repo, tree, sha = lost
    command = f"git branch rescued {sha}"
    result = _guard(repo).handle(_bash(command, tree))
    assert result.decision == Decision.ALLOW
    assert any("rescue" in line.lower() for line in result.context or [])
    assert git(repo, "config", "--get", "branch.rescued.hooksDaemonRescued") == sha


def test_single_branch_mode_accepts_a_rescue(lost: tuple[Path, Path, str]) -> None:
    repo, tree, sha = lost
    guard = _guard(repo, mode="single-branch")
    assert guard.handle(_bash(f"git branch rescued {sha}", tree)).decision == Decision.ALLOW
    assert guard.handle(_bash("git switch -c feat", tree)).decision == Decision.DENY
