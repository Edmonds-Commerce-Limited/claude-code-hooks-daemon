"""A commit made with git plumbing is judged like ``git commit`` (GitHub #1087).

``git write-tree`` and ``git commit-tree`` in one command record the index, exactly as a
bare ``git commit`` does. A tree the command does not write itself cannot be tied to the
index, so there the guard says that it was not judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.done_worktree import git, git_environment, write

from claude_code_hooks_daemon.core import Decision, GatingResult, ProjectContext
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.handlers.pre_tool_use.conflict_marker_commit_gate import (
    ConflictMarkerCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.remote_docs_commit_gate import (
    RemoteDocsCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler

_PATTERN = {"name": "probe-marker", "pattern": "PROBE-MARKER-[0-9]+", "description": "d"}
_HIT = "this line carries PROBE-MARKER-42\n"
_DOCUMENT = "remote-docs/example.com/page.md"
_NOTE = "commit-tree"

_PLUMBING = (
    'T=$(git write-tree) && C=$(git commit-tree "$T" -p HEAD -m msg) && git update-ref HEAD "$C"'
)
_NESTED = 'git reset --soft "$(git commit-tree "$(git write-tree)" -p HEAD -m msg)"'
_FORMS = pytest.mark.parametrize("command", [_PLUMBING, _NESTED], ids=["steps", "nested"])
_GIVEN_TREE = "git commit-tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904 -p HEAD -m msg"


@pytest.fixture(autouse=True)
def project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    reset_data_layer()
    git_environment(monkeypatch, tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    write(root / "README.txt", "x\n")
    git(root, "add", "README.txt")
    git(root, "commit", "--quiet", "-m", "first")
    monkeypatch.setattr(ProjectContext, "project_root", lambda: root)
    return root


@pytest.fixture
def terms() -> SensitiveContentHandler:
    handler = SensitiveContentHandler()
    handler._public_patterns = [_PATTERN]
    return handler


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _judge(handler: PreToolUseHandlerBase, command: str, cwd: Path) -> GatingResult:
    payload = _payload(command, cwd)
    if not handler.matches(payload):
        return GatingResult(decision=Decision.ALLOW)
    return handler.handle(payload)


def _stage(root: Path, name: str, text: str) -> None:
    write(root / name, text)
    git(root, "add", name)


@_FORMS
def test_a_staged_term_is_denied(
    project: Path, terms: SensitiveContentHandler, command: str
) -> None:
    _stage(project, "notes.txt", _HIT)
    result = _judge(terms, command, project)
    assert result.decision == Decision.DENY
    assert "notes.txt" in (result.reason or "")


def test_a_term_the_same_command_stages_is_denied(
    project: Path, terms: SensitiveContentHandler
) -> None:
    write(project / "notes.txt", _HIT)
    result = _judge(terms, f"git add notes.txt && {_PLUMBING}", project)
    assert result.decision == Decision.DENY


def test_a_term_in_the_message_is_denied(project: Path, terms: SensitiveContentHandler) -> None:
    result = _judge(terms, _PLUMBING.replace("msg", "'about PROBE-MARKER-7'"), project)
    assert result.decision == Decision.DENY


@_FORMS
def test_a_broken_file_is_reported(project: Path, command: str) -> None:
    _stage(project, "broken.py", "def broken(\n")
    assert "broken.py" in "\n".join(_judge(StagedLintGateHandler(), command, project).context)


@_FORMS
def test_an_unattributed_document_is_denied(project: Path, command: str) -> None:
    _stage(project, _DOCUMENT, "# prose, no provenance\n")
    result = _judge(RemoteDocsCommitGateHandler(), command, project)
    assert result.decision == Decision.DENY


@_FORMS
def test_a_conflict_marker_is_denied(project: Path, command: str) -> None:
    ours, theirs = "<" * 7 + " HEAD", ">" * 7 + " topic"
    _stage(project, "merged.txt", f"{ours}\na\n{'=' * 7}\nb\n{theirs}\n")
    result = _judge(ConflictMarkerCommitGateHandler(), command, project)
    assert result.decision == Decision.DENY


@_FORMS
def test_a_clean_index_passes_without_a_word(
    project: Path, terms: SensitiveContentHandler, command: str
) -> None:
    _stage(project, "fine.txt", "nothing here\n")
    for handler in (terms, StagedLintGateHandler(), RemoteDocsCommitGateHandler()):
        result = _judge(handler, command, project)
        assert result.decision == Decision.ALLOW
        assert not result.context


def test_a_tree_from_elsewhere_is_said_to_be_unjudged(
    project: Path, terms: SensitiveContentHandler
) -> None:
    _stage(project, "notes.txt", _HIT)
    result = _judge(terms, _GIVEN_TREE, project)
    assert result.decision == Decision.ALLOW
    assert _NOTE in "\n".join(result.context)


def test_a_tree_of_another_index_is_said_to_be_unjudged(
    project: Path, terms: SensitiveContentHandler
) -> None:
    result = _judge(terms, f"export GIT_INDEX_FILE=other.index && {_PLUMBING}", project)
    assert result.decision == Decision.ALLOW
    assert "GIT_INDEX_FILE" in "\n".join(result.context)


@pytest.mark.parametrize(
    "command",
    ["git write-tree", "echo 'git commit-tree'", "echo '$(git commit-tree x)'", "git log -1"],
)
def test_a_command_that_records_nothing_is_left_alone(
    project: Path, terms: SensitiveContentHandler, command: str
) -> None:
    _stage(project, "notes.txt", _HIT)
    result = _judge(terms, command, project)
    assert result.decision == Decision.ALLOW
    assert not result.context
