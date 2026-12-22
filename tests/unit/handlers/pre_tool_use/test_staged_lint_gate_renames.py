"""The staged lint gate judges a renamed-and-edited file like any other staged file.

git's default rename detection reports a renamed file's destination with status
``R``; the commit-time lint must still check that destination's content.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import (
    StagedLintGateHandler,
    staged_lint_report,
)

_BODY = "".join(f"def f{i}() -> int:\n    return {i}\n" for i in range(20))
_BROKEN_TAIL = "def broken(\n"


@pytest.fixture(autouse=True)
def _reset_data_layer() -> Any:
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
    (root / "old.py").write_text(_BODY)
    (root / "README.md").write_text("# repo\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture()
def handler() -> StagedLintGateHandler:
    gate = StagedLintGateHandler()
    gate._mode = "block"
    return gate


def _handle(handler: StagedLintGateHandler, repo: Path) -> Any:
    target = (
        "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate."
        "ProjectContext.project_root"
    )
    hook_input = {"tool_name": "Bash", "tool_input": {"command": 'git commit -m "x"'}}
    with patch(target, return_value=repo):
        return handler.handle(hook_input)


def _rename_and_break(repo: Path, new: str = "new.py") -> None:
    _git(repo, "mv", "old.py", new)
    (repo / new).write_text(_BODY + _BROKEN_TAIL)
    _git(repo, "add", new)


class TestRenamedFilesAreLinted:
    def test_renamed_and_edited_file_with_a_syntax_error_is_denied(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        _rename_and_break(repo)

        result = _handle(handler, repo)

        assert result.decision == Decision.DENY
        assert "new.py" in (result.reason or "")

    def test_the_same_file_without_a_rename_is_denied_too(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        (repo / "old.py").write_text(_BODY + _BROKEN_TAIL)
        _git(repo, "add", "old.py")

        assert _handle(handler, repo).decision == Decision.DENY

    def test_a_clean_rename_is_allowed(self, handler: StagedLintGateHandler, repo: Path) -> None:
        _git(repo, "mv", "old.py", "new.py")

        assert _handle(handler, repo).decision == Decision.ALLOW

    def test_a_repo_local_renames_true_setting_changes_nothing(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.renames", "true")
        _rename_and_break(repo)

        assert _handle(handler, repo).decision == Decision.DENY

    def test_a_repo_local_copies_setting_still_lints_the_destination(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.renames", "copies")
        _rename_and_break(repo)

        assert _handle(handler, repo).decision == Decision.DENY

    def test_a_rename_that_also_changes_the_mode_is_linted(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        _rename_and_break(repo)
        (repo / "new.py").chmod(0o755)
        _git(repo, "add", "new.py")

        assert _handle(handler, repo).decision == Decision.DENY

    def test_two_renames_in_one_commit_are_both_linted(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        (repo / "second.py").write_text(_BODY + "x = 1\n")
        _git(repo, "add", "second.py")
        _git(repo, "commit", "-q", "-m", "second")
        _git(repo, "mv", "old.py", "new_a.py")
        _git(repo, "mv", "second.py", "new_b.py")
        (repo / "new_b.py").write_text(_BODY + "x = 1\n" + _BROKEN_TAIL)
        _git(repo, "add", "new_b.py")

        result = _handle(handler, repo)

        assert result.decision == Decision.DENY
        assert "new_b.py" in (result.reason or "")

    def test_an_empty_file_renamed_does_not_crash(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        (repo / "empty.py").write_text("")
        _git(repo, "add", "empty.py")
        _git(repo, "commit", "-q", "-m", "empty")
        _git(repo, "mv", "empty.py", "renamed_empty.py")

        assert _handle(handler, repo).decision == Decision.ALLOW

    def test_a_binary_file_renamed_does_not_crash(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        (repo / "blob.bin").write_bytes(b"\x00\x01\x02" * 200)
        _git(repo, "add", "blob.bin")
        _git(repo, "commit", "-q", "-m", "blob")
        _git(repo, "mv", "blob.bin", "blob2.bin")

        assert _handle(handler, repo).decision == Decision.ALLOW


class TestStagedLintReportCoversRenames:
    def test_the_plans_verb_report_names_a_renamed_and_edited_file(self, repo: Path) -> None:
        _rename_and_break(repo)

        report = staged_lint_report(repo, {})

        assert report is not None
        assert "new.py" in report


class TestPathspecCommitLintsARenamedFile:
    def test_a_pathspec_commit_naming_both_sides_of_a_rename_lints_the_destination(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        _rename_and_break(repo)
        target = (
            "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate."
            "ProjectContext.project_root"
        )
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": 'git commit -m "x" old.py new.py'},
        }

        with patch(target, return_value=repo):
            result = handler.handle(hook_input)

        assert result.decision == Decision.DENY
        assert "new.py" in (result.reason or "")


class TestTypeChangedFilesAreLinted:
    def test_a_symlink_replaced_by_a_broken_regular_file_is_denied(
        self, handler: StagedLintGateHandler, repo: Path
    ) -> None:
        (repo / "link.py").symlink_to("old.py")
        _git(repo, "add", "link.py")
        _git(repo, "commit", "-q", "-m", "link")
        (repo / "link.py").unlink()
        (repo / "link.py").write_text(_BROKEN_TAIL)
        _git(repo, "add", "link.py")

        result = _handle(handler, repo)

        assert result.decision == Decision.DENY
        assert "link.py" in (result.reason or "")
