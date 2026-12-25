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


_PLACES = pytest.mark.parametrize(
    "shape",
    [
        "cd {place} && {plumbing}",
        "(cd {place} && {plumbing})",
        "true; cd {place} && {plumbing}; git log -1",
    ],
    ids=["cd", "subshell", "between"],
)


def _placed_by_option(command: str, place: Path) -> str:
    return command.replace("git ", f"git -C {place} ")


def _repository(root: Path) -> Path:
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    write(root / "README.txt", "x\n")
    git(root, "add", "README.txt")
    git(root, "commit", "--quiet", "-m", "first")
    return root


def _verdicts(command: str, cwd: Path, terms: SensitiveContentHandler) -> list[Decision]:
    gates = (terms, RemoteDocsCommitGateHandler(), ConflictMarkerCommitGateHandler())
    return [_judge(gate, command, cwd).decision for gate in gates]


def _dirty(root: Path) -> None:
    """Stage one file for each gate that denies."""
    ours, theirs = "<" * 7 + " HEAD", ">" * 7 + " topic"
    _stage(root, "notes.txt", _HIT)
    _stage(root, _DOCUMENT, "# prose, no provenance\n")
    _stage(root, "merged.txt", f"{ours}\na\n{'=' * 7}\nb\n{theirs}\n")


@_FORMS
@_PLACES
def test_the_projects_index_does_not_count_in_another_repository(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str, shape: str
) -> None:
    other = _repository(tmp_path / "other")
    _dirty(project)
    placed = shape.format(place=other, plumbing=command)
    assert _verdicts(placed, project, terms) == [Decision.ALLOW] * 3


@_FORMS
def test_an_option_names_the_other_repository_as_well(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str
) -> None:
    other = _repository(tmp_path / "other")
    _dirty(project)
    assert _verdicts(_placed_by_option(command, other), project, terms) == [Decision.ALLOW] * 3


@_FORMS
@_PLACES
def test_another_repository_is_judged_as_an_ordinary_commit_there_is(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str, shape: str
) -> None:
    other = _repository(tmp_path / "other")
    _dirty(other)
    ordinary = shape.format(place=other, plumbing="git commit -m msg")
    placed = shape.format(place=other, plumbing=command)
    assert _verdicts(placed, project, terms) == _verdicts(ordinary, project, terms)


@_FORMS
@pytest.mark.parametrize("dirty", ["worktree", "main"])
def test_a_linked_worktree_is_judged_by_its_own_index(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str, dirty: str
) -> None:
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "--quiet", "-b", "topic", str(linked))
    _dirty(linked if dirty == "worktree" else project)
    expected = [Decision.DENY if dirty == "worktree" else Decision.ALLOW] * 3
    assert _verdicts(_placed_by_option(command, linked), project, terms) == expected
    assert _verdicts(f"cd {linked} && {command}", project, terms) == expected


@_FORMS
def test_a_move_that_may_not_have_happened_keeps_the_project_judged(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str
) -> None:
    other = _repository(tmp_path / "other")
    _dirty(project)
    placed = f"cd {other}; {command}"
    ordinary = f"cd {other}; git commit -m msg"
    assert _verdicts(placed, project, terms) == _verdicts(ordinary, project, terms)


@pytest.mark.parametrize(
    "command",
    [
        "cd {other} && git status && cd {project} && " + _NESTED,
        "(cd {other} && git status); " + _NESTED,
        "git commit-tree $(git write-tree) -m msg 2>&1 | cat",
        "C=`git commit-tree $(git write-tree) -m msg` # it's a comment",
        "git commit-tree $(git write-tree) -F - <<'EOF'\nit's; a | message\nEOF",
        "bash -c 'git commit-tree $(git write-tree) -m msg'",
        "git write-tree | xargs -I{} git commit-tree {} -m msg",
        "if true; then " + _NESTED + "; fi",
    ],
)
def test_a_commit_in_the_project_is_still_judged(
    project: Path, tmp_path: Path, terms: SensitiveContentHandler, command: str
) -> None:
    other = _repository(tmp_path / "other")
    _dirty(project)
    placed = command.replace("{other}", str(other)).replace("{project}", str(project))
    assert _verdicts(placed, project, terms) == [Decision.DENY] * 3


_MESSAGES = (
    "git commit-tree $(git write-tree) -F - <<'E'\n{text}\nE",
    "git commit-tree \"$(git write-tree)\" <<'E'\n{text}\nE",
    "c=$(git commit-tree $(git write-tree) -p HEAD <<'E'\n{text}\nE\n) && git update-ref HEAD $c",
    "git commit-tree HEAD^{{tree}} <<E\n{text}\nE",
    "printf '%s' '{text}' > m.txt && git commit-tree $(git write-tree) -F m.txt",
    "cat > m.txt <<'E'\n{text}\nE\ngit commit-tree $(git write-tree) -F m.txt",
)


@pytest.mark.parametrize("message", _MESSAGES)
def test_a_term_in_a_message_that_is_no_argument_is_denied(
    project: Path, terms: SensitiveContentHandler, message: str
) -> None:
    result = _judge(terms, message.format(text="a line\nwith PROBE-MARKER-42"), project)
    assert result.decision is Decision.DENY


def test_a_term_in_a_message_file_is_denied(project: Path, terms: SensitiveContentHandler) -> None:
    (project / "m.txt").write_text("with PROBE-MARKER-42\n", encoding="utf-8")
    for command in (
        "git commit-tree $(git write-tree) -F m.txt",
        "c=$(git commit-tree $(git write-tree) -F m.txt) && git update-ref HEAD $c",
        'git reset --soft "$(git commit-tree "$(git write-tree)" -p HEAD -F m.txt)"',
        "c=`git commit-tree HEAD^{tree} -F m.txt`",
        "git commit-tree HEAD^{tree} -Fm.txt",
        "git commit-tree HEAD^{tree} < m.txt",
        "cat m.txt | git commit-tree HEAD^{tree}",
        'git reset --soft "$(cat m.txt | git commit-tree HEAD^{tree} -p HEAD)"',
        "git commit -Fm.txt",
        "git commit -F - < m.txt",
        "git commit -F /dev/stdin < m.txt",
        "git tag -a v1 -F - < m.txt",
        "cat m.txt | git commit -F -",
    ):
        assert _judge(terms, command, project).decision is Decision.DENY, command


@pytest.mark.parametrize("message", _MESSAGES)
def test_a_message_without_one_passes(
    project: Path, terms: SensitiveContentHandler, message: str
) -> None:
    assert _judge(terms, message.format(text="a line"), project).decision is Decision.ALLOW


def test_a_heredoc_of_another_command_is_not_the_message(
    project: Path, terms: SensitiveContentHandler
) -> None:
    command = "cat <<'E'\nPROBE-MARKER-42\nE\ngit commit-tree $(git write-tree) -m x"
    assert _judge(terms, command, project).decision is Decision.ALLOW


@pytest.mark.parametrize(
    "message",
    [
        "echo '{text}' | git commit-tree HEAD^{{tree}}",
        "printf '%s' '{text}' | git commit-tree HEAD^{{tree}} -p HEAD",
        "git commit-tree HEAD^{{tree}} <<< '{text}'",
        "c=$(echo '{text}' | git commit-tree $(git write-tree)) && git update-ref HEAD $c",
        "git reset --soft \"$(echo '{text}' | git commit-tree HEAD^{{tree}} -p HEAD)\"",
        "echo '{text}' | git commit -F -",
        "printf '%s' '{text}' | git commit -F -",
        "git commit -F - <<< '{text}'",
        "echo '{text}' | git commit -F /dev/stdin",
    ],
)
def test_a_term_that_is_piped_in_is_denied(
    project: Path, terms: SensitiveContentHandler, message: str
) -> None:
    denied = _judge(terms, message.format(text="with PROBE-MARKER-42"), project)
    assert denied.decision is Decision.DENY
    assert _judge(terms, message.format(text="a line"), project).decision is Decision.ALLOW
