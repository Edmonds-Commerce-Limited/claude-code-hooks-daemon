"""A commit that names another index or repository is still linted, and says it may not be the one checked."""

from __future__ import annotations

import os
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
_ADVISORY = "alternate git location"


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


def _git_env(repo: Path, index: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
        env={**os.environ, "GIT_INDEX_FILE": str(index)},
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


def _handle(repo: Path, command: str, mode: str = "block") -> Any:
    gate = StagedLintGateHandler()
    gate._mode = mode
    target = (
        "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate."
        "ProjectContext.project_root"
    )
    with patch(target, return_value=repo):
        return gate.handle(
            {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}
        )


def _said(result: Any) -> str:
    return "\n".join([result.reason or "", *(result.context or [])])


_NO_OP_PREFIXES = [
    "GIT_OBJECT_DIRECTORY={repo}/.git/objects git commit -m x",
    "GIT_OBJECT_DIRECTORY=.git/objects git commit -m x",
    "GIT_DIR={repo}/.git git commit -m x",
    "GIT_DIR=.git git commit -m x",
    "GIT_WORK_TREE={repo} git commit -m x",
    "GIT_WORK_TREE=. git commit -m x",
    "GIT_COMMON_DIR={repo}/.git git commit -m x",
    "git -c core.worktree={repo} commit -m x",
    "git --config-env=core.worktree=SOME_ENV commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.worktree GIT_CONFIG_VALUE_0={repo} git commit -m x",
    "GIT_CONFIG_PARAMETERS=\"'core.worktree={repo}'\" git commit -m x",
]


class TestAnotherGitLocationIsLintedAndSaidMayNotBeWhatWasChecked:
    @pytest.mark.parametrize("template", _NO_OP_PREFIXES)
    def test_a_staged_lint_error_is_still_denied_with_the_advisory(
        self, repo: Path, template: str
    ) -> None:
        result = _handle(repo, template.format(repo=repo))

        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)

    @pytest.mark.parametrize("template", _NO_OP_PREFIXES)
    def test_warn_mode_still_reports_the_finding_with_the_advisory(
        self, repo: Path, template: str
    ) -> None:
        result = _handle(repo, template.format(repo=repo), mode="warn")

        assert result.decision == Decision.ALLOW
        assert "bad.py" in _said(result)
        assert _ADVISORY in _said(result)

    @pytest.mark.parametrize("template", _NO_OP_PREFIXES)
    def test_a_clean_commit_is_allowed_with_the_advisory(self, repo: Path, template: str) -> None:
        _git(repo, "rm", "-q", "--cached", "bad.py")

        result = _handle(repo, template.format(repo=repo))

        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)

    def test_a_literal_index_file_is_the_index_that_is_linted(
        self, repo: Path, tmp_path: Path
    ) -> None:
        alternate = tmp_path / "scratch.index"
        _git_env(repo, alternate, "read-tree", "HEAD")
        _git_env(repo, alternate, "add", "bad.py")
        _git(repo, "rm", "-q", "--cached", "bad.py")

        result = _handle(repo, f"GIT_INDEX_FILE={alternate} git commit -m x")

        assert result.decision == Decision.DENY
        assert "bad.py" in _said(result)

    def test_a_literal_git_dir_and_work_tree_is_the_repository_that_is_linted(
        self, repo: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _git(other, "init", "-q")
        (other / "worse.py").write_text(_BROKEN)
        _git(other, "add", "worse.py")
        _git(repo, "rm", "-q", "--cached", "bad.py")

        result = _handle(repo, f"git --git-dir={other}/.git --work-tree={other} commit -m x")

        assert result.decision == Decision.DENY
        assert "worse.py" in _said(result)

    def test_a_shell_computed_location_is_judged_from_where_the_commit_runs(
        self, repo: Path
    ) -> None:
        result = _handle(repo, "GIT_INDEX_FILE=$SOME_INDEX git commit -m x")

        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)

    def test_the_same_commit_without_one_is_still_denied(self, repo: Path) -> None:
        result = _handle(repo, "git commit -m x")

        assert result.decision == Decision.DENY
        assert _ADVISORY not in _said(result)
