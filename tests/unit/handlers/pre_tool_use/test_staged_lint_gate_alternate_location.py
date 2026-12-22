"""A commit that names another index or repository is not linted against this one, and says so."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import (
    StagedLintGateHandler,
)

_BROKEN = "def broken(\n"


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    reset_data_layer()
    yield
    reset_data_layer()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "probe@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "README.md").write_text("# repo\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    (root / "bad.py").write_text(_BROKEN)
    _git(root, "add", "bad.py")
    return root


def _handle(repo: Path, command: str) -> Any:
    gate = StagedLintGateHandler()
    gate._mode = "block"
    target = (
        "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate."
        "ProjectContext.project_root"
    )
    with patch(target, return_value=repo):
        return gate.handle(
            {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}
        )


class TestAnotherGitLocationIsSaidNotChecked:
    @pytest.mark.parametrize(
        "command",
        [
            "GIT_INDEX_FILE=/elsewhere/index git commit -m x",
            "GIT_DIR=/elsewhere/.git git commit -m x",
            "GIT_WORK_TREE=/elsewhere git commit -m x",
            "git --git-dir=/elsewhere/.git commit -m x",
            "git --work-tree=/elsewhere commit -m x",
            "git -c core.worktree=/elsewhere commit -m x",
            "GIT_COMMON_DIR=/elsewhere git commit -m x",
            "GIT_OBJECT_DIRECTORY=/elsewhere git commit -m x",
        ],
    )
    def test_the_commit_is_allowed_with_a_not_checked_advisory(
        self, repo: Path, command: str
    ) -> None:
        result = _handle(repo, command)

        assert result.decision == Decision.ALLOW
        assert "not checked" in " ".join(result.context or [])

    def test_the_same_commit_without_one_is_still_denied(self, repo: Path) -> None:
        assert _handle(repo, "git commit -m x").decision == Decision.DENY
