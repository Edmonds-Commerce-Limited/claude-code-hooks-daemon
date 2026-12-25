"""A message file is read in the folder the commit runs in (GitHub #1176)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.done_worktree import git, git_environment, write

from claude_code_hooks_daemon.constants import HookInputField, ToolName
from claude_code_hooks_daemon.core import Decision, ProjectContext
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.github_auto_close_keywords import (
    GithubAutoCloseKeywordsHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)

_TERM = "PROBE-MARKER-42"

_FORMS = pytest.mark.parametrize(
    "command",
    [
        "cd sub && git commit -F m.txt",
        "cd sub && git commit -qF m.txt",
        "cd sub && git commit -F - < m.txt",
        "cd sub && cat m.txt | git commit -F -",
        "cd sub && git tag -a v1 -F m.txt",
        "cd sub && gh pr create --title x --body-file m.txt",
        "cd sub && git commit-tree HEAD^{tree} -F m.txt",
        "cd sub && git commit-tree HEAD^{tree} < m.txt",
        "cd sub; git commit -F m.txt",
        "git -C sub commit -F m.txt",
        "(cd sub && git commit -Fm.txt)",
        "(cd sub && git commit -F m.txt)",
        "(cd sub && git commit --file=m.txt)",
        "(cd sub && git commit -F m.txt);",
    ],
)


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {
        HookInputField.TOOL_NAME: ToolName.BASH,
        HookInputField.TOOL_INPUT: {"command": command},
        HookInputField.CWD: str(cwd),
    }


@pytest.fixture(autouse=True)
def project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    reset_data_layer()
    git_environment(monkeypatch, tmp_path)
    root = tmp_path / "project"
    (root / "sub").mkdir(parents=True)
    git(root, "init", "--quiet", "-b", "main")
    write(root / "README.txt", "x\n")
    git(root, "add", "README.txt")
    git(root, "commit", "--quiet", "-m", "first")
    monkeypatch.setattr(ProjectContext, "project_root", lambda: root)
    return root


@pytest.fixture
def terms() -> SensitiveContentHandler:
    handler = SensitiveContentHandler()
    handler._public_patterns = [
        {"name": "probe-marker", "pattern": "PROBE-MARKER-[0-9]+", "description": "d"}
    ]
    return handler


def _denied(handler: SensitiveContentHandler, command: str, cwd: Path) -> bool:
    payload = _payload(command, cwd)
    return handler.matches(payload) and handler.handle(payload).decision is Decision.DENY


@_FORMS
def test_the_file_beside_the_commit_is_the_one_read(
    project: Path, terms: SensitiveContentHandler, command: str
) -> None:
    (project / "sub" / "m.txt").write_text(_TERM, encoding="utf-8")
    assert _denied(terms, command, project)


@pytest.mark.parametrize("command", ["cd sub && git commit -F m.txt", "git -C sub commit -F m.txt"])
def test_a_file_of_the_same_name_elsewhere_is_not(
    project: Path, terms: SensitiveContentHandler, command: str
) -> None:
    (project / "sub" / "m.txt").write_text("a line", encoding="utf-8")
    (project / "m.txt").write_text(_TERM, encoding="utf-8")
    assert not _denied(terms, command, project)


def test_a_file_the_command_writes_before_it_moves(
    project: Path, terms: SensitiveContentHandler
) -> None:
    command = f"echo '{_TERM}' > sub/m.txt && cd sub && git commit -F m.txt"
    assert _denied(terms, command, project)


def test_a_closing_keyword_is_found_there_too(project: Path) -> None:
    (project / "sub" / "m.txt").write_text("Fixes #12", encoding="utf-8")
    handler = GithubAutoCloseKeywordsHandler()
    assert handler.matches(_payload("cd sub && git commit -F m.txt", project))
