"""The plan and document gates and a path that the command keeps in a variable (GitHub #1231).

A plain value gets the answer of the path written out, whether that allows or refuses. A path that
only the running shell knows is judged as one that names nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use import test_conflict_marker_commit_gate as conflict_rows
from tests.unit.handlers.pre_tool_use import test_docs_qa_commit_gate as docs_rows
from tests.unit.handlers.pre_tool_use import test_plan_qa_commit_gate as plan_rows
from tests.unit.handlers.pre_tool_use.test_plan_qa_commit_gate import repo as repo

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy, DocumentationQaPolicy
from claude_code_hooks_daemon.handlers.pre_tool_use.conflict_marker_commit_gate import (
    ConflictMarkerCommitGateHandler,
)

_PLANS = "CLAUDE/Plan"
_OPEN = f"{_PLANS}/00001-first"
_DONE = f"{_PLANS}/Completed/00001-first"
_INDEX = f"{_PLANS}/README.md"
_ENTRY = "JOURNAL/2026-01-01/101500Z-progress-abc123.md"
_ENTRY_TEXT = "# An entry\n\n" + "".join(f"This is line {number}.\n" for number in range(20))
_COMMIT = 'git commit -m "Plan 00001: done" --'
_FINISHED = "# Plan 00001: first\n\n**Status**: Complete (2026-01-02)\n"
#: Long enough for git to see that the file moved, though its status changes.
_PLAN_TEXT = "".join(f"\nThe plan says {number}.\n" for number in range(20))
_JOURNAL_CHECK = "journal-dayfile-is-today"
_MOVE_CHECK = "terminal-state-atomic"
_PLACE_CHECK = "location-status-coherence"
#: One path, spelled in full, through a plain value, and through one that nobody can know here.
_SPELLINGS = {
    "written-out": ("", "{path}"),
    "plain-value": ("P={path}; ", "$P"),
    "quoted-value": ('P="{path}"; ', '"$P"'),
    "unknown-value": ("P=$(echo {path}); ", '"$P"'),
}
_UNKNOWN = "unknown-value"
_KNOWN = [name for name in _SPELLINGS if name != _UNKNOWN]


def _spelled(spelling: str, path: str) -> tuple[str, str]:
    """What stands in front of the command, and the word that names ``path`` in it."""
    front, word = _SPELLINGS[spelling]
    return front.replace("{path}", path), word.replace("{path}", path)


def _with_a_long_plan(repo: Path) -> None:
    """Commit a plan of some length, so that git sees where it moves."""
    with (repo / _OPEN / "PLAN.md").open("a") as plan:
        plan.write(_PLAN_TEXT)
    plan_rows._git(repo, "add", "-A")
    plan_rows._git(repo, "commit", "-m", "a long plan")


def _with_a_journal(repo: Path) -> None:
    """Commit one journal entry of the plan, and a plan of some length."""
    _with_a_long_plan(repo)
    entry = repo / _OPEN / _ENTRY
    entry.parent.mkdir(parents=True)
    entry.write_text(_ENTRY_TEXT)
    plan_rows._git(repo, "add", "-A")
    plan_rows._git(repo, "commit", "-m", "an entry")


def _archive(repo: Path) -> None:
    """Move the plan of ``repo`` to the finished ones, staged as a whole."""
    plan_rows._git(repo, "mv", _OPEN, _DONE)
    (repo / _DONE / "PLAN.md").write_text(f"{_FINISHED}\n- [x] ✅ **Task 1.1**: x\n{_PLAN_TEXT}")
    (repo / _INDEX).write_text(
        "# Plans Index\n\n## Completed Plans\n\n"
        "- [00001: first](Completed/00001-first/PLAN.md) - Complete\n"
    )
    plan_rows._git(repo, "add", "-A")


def _plan_verdict(repo: Path, command: str) -> Any:
    with plan_rows._patched_root(repo):
        return plan_rows._handler("block").handle(
            plan_rows._bash_input(command, cwd=str(repo)),
        )


def _allowed(result: Any) -> None:
    assert result.decision == Decision.ALLOW, result.reason


def _refused(result: Any, check: str) -> None:
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert check in result.reason


def _move(repo: Path, spelling: str, staged: str) -> Any:
    """The verdict on a whole move whose new folder is spelled like that."""
    _with_a_journal(repo)
    _archive(repo)
    front, new = _spelled(spelling, _DONE)
    add = staged.replace("{new}", new)
    return _plan_verdict(repo, f"{front}{add}{_COMMIT} {_OPEN} {new} {_INDEX}")


@pytest.mark.parametrize("staged", ["", "git add {new} && "], ids=["commit", "add-and-commit"])
@pytest.mark.parametrize("spelling", _KNOWN)
def test_a_plan_moved_as_a_whole_may_be_committed(repo: Path, spelling: str, staged: str) -> None:
    _allowed(_move(repo, spelling, staged))


@pytest.mark.parametrize("staged", ["", "git add {new} && "], ids=["commit", "add-and-commit"])
def test_known_limit_a_whole_move_beside_an_unknown_path_is_refused(
    repo: Path, staged: str
) -> None:
    """The way on is the path written out."""
    _refused(_move(repo, _UNKNOWN, staged), _JOURNAL_CHECK)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_moved_plan_whose_paths_all_begin_with_a_variable_may_be_committed(
    repo: Path, spelling: str
) -> None:
    _with_a_journal(repo)
    _archive(repo)
    front, plans = _spelled(spelling, _PLANS)
    paths = " ".join(path.replace(_PLANS, plans) for path in (_OPEN, _DONE, _INDEX))

    _allowed(_plan_verdict(repo, f"{front}{_COMMIT} {paths}"))


@pytest.mark.parametrize("spelling", _KNOWN)
def test_a_moved_plan_whose_index_stands_in_a_variable_may_be_committed(
    repo: Path, spelling: str
) -> None:
    _with_a_journal(repo)
    _archive(repo)
    front, index = _spelled(spelling, _INDEX)

    _allowed(_plan_verdict(repo, f"{front}{_COMMIT} {_OPEN} {_DONE} {index}"))


def test_known_limit_an_index_behind_an_unknown_path_is_not_seen(repo: Path) -> None:
    _with_a_journal(repo)
    _archive(repo)
    front, index = _spelled(_UNKNOWN, _INDEX)

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {_OPEN} {_DONE} {index}"), _MOVE_CHECK)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_moved_plan_whose_index_is_only_staged_is_refused(repo: Path, spelling: str) -> None:
    (repo / "a.txt").write_text("a\n")
    _with_a_journal(repo)
    _archive(repo)
    front, path = _spelled(spelling, "a.txt")

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {_OPEN} {_DONE} {path}"), _MOVE_CHECK)


@pytest.mark.parametrize("path", [_INDEX, "a.txt"], ids=["the-index", "another-file"])
def test_a_plain_value_beside_an_unknown_one_is_not_read(repo: Path, path: str) -> None:
    """Known limit: that the other file is not the index is not seen."""
    (repo / "a.txt").write_text("a\n")
    _with_a_long_plan(repo)
    _archive(repo)

    command = f'P={_DONE}; X=$(echo {path}); {_COMMIT} {_OPEN} "$P" "$X"'

    _allowed(_plan_verdict(repo, command))


def test_the_same_move_beside_another_file_written_out_is_refused(repo: Path) -> None:
    (repo / "a.txt").write_text("a\n")
    _with_a_long_plan(repo)
    _archive(repo)

    _refused(_plan_verdict(repo, f"{_COMMIT} {_OPEN} {_DONE} a.txt"), _MOVE_CHECK)


@pytest.mark.parametrize("spelling", _KNOWN)
def test_a_deleted_journal_entry_is_refused(repo: Path, spelling: str) -> None:
    _with_a_journal(repo)
    plan_rows._git(repo, "rm", f"{_OPEN}/{_ENTRY}")
    front, entry = _spelled(spelling, f"{_OPEN}/{_ENTRY}")

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {entry}"), _JOURNAL_CHECK)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_journal_entry_moved_and_changed_is_refused(repo: Path, spelling: str) -> None:
    _with_a_journal(repo)
    _archive(repo)
    (repo / _DONE / _ENTRY).write_text(_ENTRY_TEXT.replace("line 3", "another line"))
    plan_rows._git(repo, "add", "-A")
    front, new = _spelled(spelling, _DONE)

    result = _plan_verdict(repo, f"{front}{_COMMIT} {_OPEN} {new} {_INDEX}")

    _refused(result, _JOURNAL_CHECK)


@pytest.mark.parametrize("spelling", _KNOWN)
def test_a_commit_of_only_the_old_folder_is_refused(repo: Path, spelling: str) -> None:
    """It deletes the entries and does not record their new place."""
    _with_a_journal(repo)
    _archive(repo)
    front, old = _spelled(spelling, _OPEN)

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {old}"), _JOURNAL_CHECK)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_commit_that_leaves_the_new_folder_out_is_refused(repo: Path, spelling: str) -> None:
    _with_a_journal(repo)
    _archive(repo)
    front, index = _spelled(spelling, _INDEX)

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {_OPEN} {index}"), _JOURNAL_CHECK)


def test_a_move_split_over_two_commits_is_refused(repo: Path) -> None:
    _with_a_journal(repo)
    _archive(repo)

    result = _plan_verdict(repo, f"{_COMMIT} {_OPEN} && {_COMMIT} {_DONE} {_INDEX}")

    _refused(result, _JOURNAL_CHECK)


@pytest.mark.parametrize("staged", [True, False], ids=["staged", "not-staged"])
@pytest.mark.parametrize("spelling", _KNOWN)
def test_a_finished_plan_that_is_not_moved_is_refused(
    repo: Path, spelling: str, staged: bool
) -> None:
    (repo / _OPEN / "PLAN.md").write_text(_FINISHED)
    if staged:
        plan_rows._git(repo, "add", "-A")
    front, plan = _spelled(spelling, f"{_OPEN}/PLAN.md")

    _refused(_plan_verdict(repo, f"{front}{_COMMIT} {plan}"), _PLACE_CHECK)


@pytest.mark.parametrize("front", ["", "echo \"$P 'q 7'\"; "], ids=["alone", "beside-a-text"])
def test_a_finished_plan_beside_a_quoted_text_is_refused(repo: Path, front: str) -> None:
    (repo / _OPEN / "PLAN.md").write_text(_FINISHED)
    plan_rows._git(repo, "add", "-A")

    _refused(_plan_verdict(repo, f"P={_OPEN}/PLAN.md; {front}{_COMMIT} $P"), _PLACE_CHECK)


def test_known_limit_a_finding_that_only_an_unknown_path_names_is_not_seen(repo: Path) -> None:
    (repo / _OPEN / "PLAN.md").write_text(_FINISHED)
    plan_rows._git(repo, "add", "-A")
    front, plan = _spelled(_UNKNOWN, f"{_OPEN}/PLAN.md")

    _allowed(_plan_verdict(repo, f"{front}{_COMMIT} {plan}"))


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_staged_finding_in_a_file_no_path_names_is_left_out(repo: Path, spelling: str) -> None:
    (repo / "a.txt").write_text("a\n")
    (repo / _OPEN / "PLAN.md").write_text(_FINISHED)
    plan_rows._git(repo, "add", "-A")
    front, path = _spelled(spelling, "a.txt")

    _allowed(_plan_verdict(repo, f"{front}{_COMMIT} {path}"))


def test_an_add_of_a_plain_value_is_read_as_before(repo: Path) -> None:
    """Without paths the commit takes what the add stages, and that stays read as everything."""
    (repo / "a.txt").write_text("a\n")
    (repo / _OPEN / "PLAN.md").write_text(_FINISHED)

    result = _plan_verdict(repo, 'P=a.txt; git add $P && git commit -m "Plan 00001: done"')

    _refused(result, _MOVE_CHECK)


def _docs(tmp_path: Path, name: str, text: str) -> Path:
    """A repository with one committed document."""
    root = tmp_path / "docs"
    docs_rows._init_repo(root)
    (root / "CLAUDE").mkdir()
    (root / "CLAUDE" / name).write_text(text)
    docs_rows._git(root, "add", "-A")
    docs_rows._git(root, "commit", "-m", "first")
    return root


def _docs_verdict(root: Path, command: str) -> Any:
    policy = DocumentationPolicy(enabled=True, qa=DocumentationQaPolicy(commit_gate_mode="block"))
    with docs_rows._patched_root(root):
        return docs_rows._handler(policy).handle(docs_rows._bash_input(command, cwd=str(root)))


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_document_moved_as_a_whole_may_be_committed(tmp_path: Path, spelling: str) -> None:
    root = _docs(tmp_path, "Foo.md", "# Foo\n\nSome text about foo.\n")
    docs_rows._git(root, "mv", "CLAUDE/Foo.md", "CLAUDE/Bar.md")
    front, new = _spelled(spelling, "CLAUDE/Bar.md")

    _allowed(_docs_verdict(root, f"{front}git commit -m x -- CLAUDE/Foo.md {new}"))


@pytest.mark.parametrize(
    ("spelling", "decision"),
    [(name, Decision.DENY) for name in _KNOWN] + [(_UNKNOWN, Decision.ALLOW)],
)
def test_a_dead_link_is_refused_where_its_document_is_read(
    tmp_path: Path, spelling: str, decision: Decision
) -> None:
    """Known limit: a document that only an unknown path names is not read."""
    root = _docs(tmp_path, "Foo.md", "# Foo\n")
    (root / "CLAUDE" / "Foo.md").write_text("See [missing](Nope.md).\n")
    docs_rows._git(root, "add", "-A")
    front, path = _spelled(spelling, "CLAUDE/Foo.md")

    assert _docs_verdict(root, f"{front}git commit -m x -- {path}").decision == decision


@pytest.mark.parametrize("front", ["", "echo \"$P 'q 7'\"; "], ids=["alone", "beside-a-text"])
def test_a_dead_link_beside_a_quoted_text_is_refused(tmp_path: Path, front: str) -> None:
    root = _docs(tmp_path, "Foo.md", "# Foo\n")
    (root / "CLAUDE" / "Foo.md").write_text("See [missing](Nope.md).\n")
    docs_rows._git(root, "add", "-A")

    result = _docs_verdict(root, f"P=CLAUDE/Foo.md; {front}git commit -m x -- $P")

    assert result.decision == Decision.DENY


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_staged_dead_link_in_a_document_no_path_names_is_left_out(
    tmp_path: Path, spelling: str
) -> None:
    root = _docs(tmp_path, "Foo.md", "# Foo\n")
    (root / "a.txt").write_text("a\n")
    (root / "CLAUDE" / "Foo.md").write_text("See [missing](Nope.md).\n")
    docs_rows._git(root, "add", "-A")
    front, path = _spelled(spelling, "a.txt")

    _allowed(_docs_verdict(root, f"{front}git commit -m x -- {path}"))


@pytest.mark.parametrize("spelling", ["plain-value", "quoted-value", _UNKNOWN])
@pytest.mark.parametrize("path", ["a.txt", "b.txt"], ids=["the-marked-file", "another-file"])
def test_the_marker_gate_judges_the_index_beside_a_variable_as_before(
    tmp_path: Path, spelling: str, path: str
) -> None:
    """Known limit: that the plain value names only the other file is not seen."""
    root = conflict_rows._init(tmp_path / "marked")
    conflict_rows._stage(root, "b.txt", "one\n")
    conflict_rows._git(root, "commit", "-m", "first")
    (root / "b.txt").write_text("two\n")
    side = "<" * 7
    conflict_rows._stage(root, "a.txt", f"{side} HEAD\none\n{'=' * 7}\ntwo\n{'>' * 7} other\n")
    front, word = _spelled(spelling, path)

    result = conflict_rows._verdict(
        ConflictMarkerCommitGateHandler(), f"{front}git commit -m x -- {word}", root
    )

    assert result.decision == Decision.DENY
