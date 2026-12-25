"""A branch made in a nested clone of another repository is not this project's (issue #614)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _repo(root: Path, branches: int) -> Path:
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    tree = _git(root, "rev-parse", "main^{tree}").strip()
    for index in range(branches):
        sha = _git(root, "commit-tree", tree, "-p", "main", "-m", f"w{index}").strip()
        _git(root, "update-ref", f"refs/heads/w{index}", sha)
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = _repo(tmp_path / "project", 0)
    (root / ".gitignore").write_text("untracked/\n")
    return root


@pytest.fixture
def nested(project: Path) -> Path:
    """A foreign repository inside the project, already past this project's cap."""
    return _repo(project / "untracked" / "repos" / "other", 5)


@pytest.fixture
def handler(project: Path) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=2, mode="block", creation_grace=0),
        duplicates=BranchDuplicatesConfig(mode="warn"),
    )
    guard._project_root_override = project
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


class TestNestedForeignClone:
    def test_creation_inside_the_nested_clone_is_not_judged(
        self, handler: BranchCreationGuardHandler, nested: Path
    ) -> None:
        result = handler.handle(_bash("git switch -c upgrade-pr", nested))
        assert result.decision == Decision.ALLOW
        assert "R-BRANCH-WIP-CAP" not in (result.reason or "")

    def test_creation_through_git_c_into_the_clone_is_not_judged(
        self, handler: BranchCreationGuardHandler, project: Path, nested: Path
    ) -> None:
        result = handler.handle(_bash(f"git -C {nested} switch -c upgrade-pr", project))
        assert result.decision == Decision.ALLOW

    def test_the_first_creation_there_says_that_no_cap_applies(
        self, handler: BranchCreationGuardHandler, project: Path, nested: Path
    ) -> None:
        """GitHub #1112: else a seat takes the silence for a pool with room."""
        event = {**_bash("git worktree add -b extra ../wt main", nested), "session_id": "s1"}
        first = handler.handle(event)
        assert first.decision == Decision.ALLOW
        assert "untracked/repos/other" in "\n".join(first.context)
        assert "not counted" in "\n".join(first.context)
        assert handler.handle(event).context == []
        assert handler.handle({**event, "session_id": "s2"}).context != []

    def test_a_creation_in_the_project_says_nothing_of_it(
        self, handler: BranchCreationGuardHandler, project: Path
    ) -> None:
        result = handler.handle(_bash("git switch -c fresh", project))
        assert "not counted" not in "\n".join(result.context)

    def test_creation_in_the_project_is_still_judged(
        self, handler: BranchCreationGuardHandler, project: Path, nested: Path
    ) -> None:
        tree = _git(project, "rev-parse", "main^{tree}").strip()
        for name in ("a", "b", "c"):
            sha = _git(project, "commit-tree", tree, "-p", "main", "-m", name).strip()
            _git(project, "update-ref", f"refs/heads/{name}", sha)
        result = handler.handle(_bash("git switch -c fresh", project))
        assert result.decision == Decision.DENY

    def test_new_work_from_the_clone_counts_the_project_pool(
        self, handler: BranchCreationGuardHandler, nested: Path
    ) -> None:
        dispatch = {
            "tool_name": "Agent",
            "tool_input": {"isolation": "worktree", "name": "x"},
            "cwd": str(nested),
        }
        assert handler.handle(dispatch).decision == Decision.ALLOW
