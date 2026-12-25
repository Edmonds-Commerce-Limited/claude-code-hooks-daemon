"""A branch made where the guard cannot place it: the refusal says whose pool it counted (#1078)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_branch_creation_guard_nested_clone import (
    _bash,
    _git,
    handler,
    nested,
    project,
)

from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

__all__ = ["handler", "nested", "project"]

_WHERE = "untracked/repos/other"


@pytest.fixture
def full(project: Path, nested: Path) -> Path:
    """The project, its own pool past the cap, with the other repository inside it."""
    tree = _git(project, "rev-parse", "main^{tree}").strip()
    for name in ("a", "b", "c"):
        sha = _git(project, "commit-tree", tree, "-p", "main", "-m", name).strip()
        _git(project, "update-ref", f"refs/heads/{name}", sha)
    return project


@pytest.mark.parametrize(
    "command",
    [
        f"git -C {_WHERE} branch topic",
        'S=untracked/repos; git -C "$S/other" branch topic',
        f"S={_WHERE} && cd $S && git switch -c topic",
        f'S={_WHERE} && git -C "${{S}}" worktree add -b topic ../wt',
    ],
)
def test_a_folder_the_command_itself_names_is_placed(
    handler: BranchCreationGuardHandler, full: Path, command: str
) -> None:
    assert handler.handle(_bash(command, full)).decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        'git -C "$ELSEWHERE" branch topic',
        "cd $(find-it) && git switch -c topic",
        "for d in a b; do git -C $d branch topic; done",
    ],
)
def test_a_refusal_over_an_unplaced_folder_says_so(
    handler: BranchCreationGuardHandler, full: Path, command: str
) -> None:
    result = handler.handle(_bash(command, full))
    assert result.decision == Decision.DENY
    said = result.reason or ""
    assert "could not be placed" in said
    assert "this project's branches were counted" in said
    assert "written out" in said


def test_a_refusal_in_the_project_does_not(handler: BranchCreationGuardHandler, full: Path) -> None:
    result = handler.handle(_bash("git switch -c topic", full))
    assert result.decision == Decision.DENY
    assert "could not be placed" not in (result.reason or "")
