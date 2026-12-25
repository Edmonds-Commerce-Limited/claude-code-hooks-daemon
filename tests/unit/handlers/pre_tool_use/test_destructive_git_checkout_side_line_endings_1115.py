"""A line-ending attribute that writes the same bytes does not stop the proof (GitHub #1115).

`* text=auto eol=lf` is in very many repositories and changes no byte on checkout, so an
untouched conflicted file still holds exactly the text git wrote. An attribute that does
change the written bytes, and any hand edit, stay refused.
"""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_checkout_side import (
    _commit,
    _conflicted_merge,
    _git,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _repo(tmp_path: Path, attributes: str) -> Path:
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _commit(repo, ".gitattributes", attributes + "\n", "attributes")
    _commit(repo, "plan.md", "line one\nline two\n", "base")
    _git(repo, "checkout", "-q", "-b", "other")
    _commit(repo, "plan.md", "line one\nOTHER two\n", "other")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "plan.md", "line one\nMAIN two\n", "main")
    _conflicted_merge(repo)
    return repo


def _decision(repo: Path) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "git checkout --theirs -- plan.md"},
        "cwd": str(repo),
    }
    handler = DestructiveGitHandler()
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input).decision


@pytest.mark.parametrize(
    "attributes",
    ["* text=auto eol=lf", "* text=auto", "*.md text", "*.md -text", "*.md eol=lf"],
)
def test_an_untouched_conflict_is_allowed(tmp_path: Path, attributes: str) -> None:
    repo = _repo(tmp_path, attributes)
    assert _decision(repo) == Decision.ALLOW
    _git(repo, "checkout", "--theirs", "--", "plan.md")
    assert (repo / "plan.md").read_bytes() == b"line one\nOTHER two\n"


def test_a_hand_edit_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "* text=auto eol=lf")
    present = repo / "plan.md"
    present.write_text(present.read_text() + "my own line\n")
    assert _decision(repo) == Decision.DENY


def test_an_edit_of_only_the_line_endings_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "* text=auto eol=lf")
    present = repo / "plan.md"
    present.write_bytes(present.read_bytes().replace(b"\n", b"\r\n"))
    assert _decision(repo) == Decision.DENY


@pytest.mark.parametrize(
    "attributes",
    ["*.md text eol=crlf", "*.md ident", "*.md filter=own", "*.md working-tree-encoding=UTF-16"],
)
def test_an_attribute_that_changes_the_bytes_is_refused(tmp_path: Path, attributes: str) -> None:
    repo = _repo(tmp_path, "* text=auto eol=lf")
    (repo / ".gitattributes").write_text(attributes + "\n")
    assert _decision(repo) == Decision.DENY


def test_a_setting_that_writes_other_line_endings_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "* text=auto")
    _git(repo, "config", "core.eol", "crlf")
    assert _decision(repo) == Decision.DENY
