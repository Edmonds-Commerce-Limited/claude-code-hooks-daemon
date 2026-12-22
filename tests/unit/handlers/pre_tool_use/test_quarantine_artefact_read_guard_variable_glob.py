"""The guard judges a variable's value, and allows a glob under an unknown directory unjudged (GitHub #1033).

A directory held in a variable the command assigns is read as its value, so a glob
under it is expanded against the index like a written path. A glob under a directory
nothing in the command pins cannot be placed: it is allowed, with an advisory that the
read was not judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"
_UNPLACED_TEXT = "could not be placed"
_NOT_JUDGED_TEXT = "the read was not judged"


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with a DETAIL artefact in a plan folder and an ordinary docs folder."""
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / "topic-opus-security-DETAIL.md").write_text("raw")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("ok")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _result(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> GatingResult:
    return handler.handle(_hook_input("Bash", {"command": command}, cwd=project))


def _decision(handler: QuarantineArtefactReadGuardHandler, project: Path, command: str) -> Decision:
    return Decision(_result(handler, project, command).decision)


def _assert_allowed_unjudged(result: GatingResult) -> None:
    """The read is allowed, and the advisory says the directory could not be placed."""
    assert Decision(result.decision) == Decision.ALLOW
    advisory = " ".join(result.context or [])
    assert _UNPLACED_TEXT in advisory
    assert _NOT_JUDGED_TEXT in advisory
    assert _UNPLACED_TEXT in (result.guidance or "")


@pytest.mark.parametrize(
    "command_template",
    [
        "P={plan}; cat $P/*",
        "P={plan} && cat $P/*",
        "cd {root} && P={plan}; cat $P/*",
        'P={plan}; cat "$P"/*',
        "P={plan}; cat ${{P}}/*",
    ],
)
def test_a_glob_under_a_known_directory_is_expanded(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command_template: str
) -> None:
    command = command_template.format(plan=project / _PLAN, root=project)
    assert _decision(handler, project, command) == Decision.DENY


@pytest.mark.parametrize("command", ["cat $UNSET/*", "P=$(pwd) && cat $P/*"])
def test_a_glob_under_an_unknown_directory_is_allowed_unjudged(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    _assert_allowed_unjudged(_result(handler, project, command))


@pytest.mark.parametrize(
    "command_template",
    [
        "cat $UNSET/* {artefact}",
        "cat $UNSET/*; cat {artefact}",
    ],
)
def test_a_deny_elsewhere_in_the_command_wins_over_the_not_judged_advisory(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command_template: str
) -> None:
    command = command_template.format(artefact=f"{_PLAN}/topic-opus-security-DETAIL.md")
    result = _result(handler, project, command)
    assert Decision(result.decision) == Decision.DENY
    assert _NOT_JUDGED_TEXT not in " ".join(result.context or [])


@pytest.mark.parametrize(
    "command_template",
    [
        "cat docs/*.md",
        "D={docs}; cat $D/*",
        "D={docs} && cat $D/*.md",
    ],
)
def test_a_glob_that_reaches_no_artefact_keeps_its_verdict(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command_template: str
) -> None:
    command = command_template.format(docs=project / "docs")
    assert _decision(handler, project, command) == Decision.ALLOW


@pytest.fixture
def empty_project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project holding no protected file at all."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("ok")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


@pytest.mark.parametrize(
    "command",
    [
        "cat $UNSET/*",
        "cat $QDIR/*",
        "cat $HOME/notes/*.md",
        'cat "$HOME"/notes/*.md',
        "cat $X/*.md",
        "cat $X/*",
        "cat $X*.log",
        "cat $X/*.log",
        "P=$(pwd) && cat $P/*",
    ],
)
def test_a_glob_under_an_unknown_directory_is_allowed_unjudged_in_a_project_with_no_file(
    handler: QuarantineArtefactReadGuardHandler,
    empty_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "a-opus-security-DETAIL.md").write_text("raw")
    monkeypatch.setenv("QDIR", str(outside))
    _assert_allowed_unjudged(_result(handler, empty_project, command))


def test_a_glob_under_an_unknown_directory_is_allowed_unjudged_without_an_index(
    handler: QuarantineArtefactReadGuardHandler,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(guard, "resolve_project_root", lambda: None)
    result = handler.handle(_hook_input("Bash", {"command": "cat $HOME/notes/*.md"}, cwd=tmp_path))
    _assert_allowed_unjudged(result)
