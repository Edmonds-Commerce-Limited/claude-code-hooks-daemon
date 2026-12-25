"""A commit in a linked worktree of the project is judged by its own index (GitHub #1088).

Agents do most of their work in linked worktrees, so a gate that judges only the main
checkout never sees most commits. Another repository is still left alone: this project's
rules are not its rules.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support.done_worktree import git, git_environment, write

from claude_code_hooks_daemon.core import Decision, GatingResult, ProjectContext
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.remote_docs_commit_gate import (
    RemoteDocsCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler

_BROKEN = "def broken(\n"
_SOUND = "VALUE = 1\n"
_UNATTRIBUTED = "# prose, no provenance\n"
_DOCUMENT = "remote-docs/example.com/page.md"

_COMMITS = pytest.mark.parametrize(
    ("command", "from_worktree"),
    [
        ("git commit -m x", True),
        ("git -C {worktree} commit -m x", False),
        ("cd {worktree} && git commit -m x", False),
        ("git -C {worktree} commit -m x -- {named}", False),
    ],
    ids=["cwd", "-C", "cd", "pathspec"],
)


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, project: Path) -> None:
    reset_data_layer()
    monkeypatch.setattr(ProjectContext, "project_root", lambda: project)


@pytest.fixture
def project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    git_environment(monkeypatch, tmp_path)
    return _repository(tmp_path / "project")


@pytest.fixture
def worktree(project: Path, tmp_path: Path) -> Path:
    where = tmp_path / "elsewhere" / "worktree"
    git(project, "worktree", "add", "--quiet", "-b", "topic", str(where))
    return where


def _repository(root: Path) -> Path:
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    _stage(root, "README.txt", "x\n")
    git(root, "commit", "--quiet", "-m", "first")
    return root


def _stage(root: Path, name: str, text: str) -> None:
    write(root / name, text)
    git(root, "add", name)


def _lint(command: str, cwd: Path) -> GatingResult:
    return StagedLintGateHandler().handle(_payload(command, cwd))


def _docs(command: str, cwd: Path) -> GatingResult:
    return RemoteDocsCommitGateHandler().handle(_payload(command, cwd))


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@_COMMITS
def test_a_broken_file_in_the_worktree_is_reported(
    project: Path, worktree: Path, command: str, from_worktree: bool
) -> None:
    _stage(worktree, "broken.py", _BROKEN)
    told = command.format(worktree=worktree, named="broken.py")
    result = _lint(told, worktree if from_worktree else project)
    assert "broken.py" in "\n".join(result.context)


@_COMMITS
def test_an_unattributed_document_in_the_worktree_is_denied(
    project: Path, worktree: Path, command: str, from_worktree: bool
) -> None:
    _stage(worktree, _DOCUMENT, _UNATTRIBUTED)
    told = command.format(worktree=worktree, named=_DOCUMENT)
    result = _docs(told, worktree if from_worktree else project)
    assert result.decision == Decision.DENY
    assert _DOCUMENT in (result.reason or "")


def test_the_main_checkouts_index_does_not_count_against_the_worktree(
    project: Path, worktree: Path
) -> None:
    _stage(project, "broken.py", _BROKEN)
    _stage(project, _DOCUMENT, _UNATTRIBUTED)
    _stage(worktree, "broken.py", _SOUND)
    assert not _lint("git commit -m x", worktree).context
    assert _docs("git commit -m x", worktree).decision == Decision.ALLOW


def test_a_file_the_same_command_stages_in_the_worktree_counts(
    project: Path, worktree: Path
) -> None:
    write(worktree / "broken.py", _BROKEN)
    command = f"cd {worktree} && git add broken.py && git commit -m x"
    assert "broken.py" in "\n".join(_lint(command, project).context)


@pytest.mark.parametrize("judge", [_lint, _docs], ids=["lint", "remote-docs"])
def test_another_repository_is_left_alone(
    tmp_path: Path, project: Path, judge: Callable[[str, Path], GatingResult]
) -> None:
    other = _repository(tmp_path / "other")
    _stage(other, "broken.py", _BROKEN)
    _stage(other, _DOCUMENT, _UNATTRIBUTED)
    result = judge(f"git -C {other} commit -m x", project)
    assert result.decision == Decision.ALLOW
    assert not result.context


def test_a_move_that_may_not_happen_is_judged_against_the_project(
    project: Path, worktree: Path
) -> None:
    _stage(project, "broken.py", _BROKEN)
    result = _lint(f"cd {worktree} || true; git commit -m x", project)
    assert "broken.py" in "\n".join(result.context)
