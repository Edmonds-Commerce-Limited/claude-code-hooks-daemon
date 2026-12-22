"""The guard judges a variable's value and a glob under an unknown directory (GitHub #1033).

A directory held in a variable the command assigns is read as its value, so a glob
under it is expanded against the index like a written path. A glob under a directory
nothing in the command pins could reach anything, and is judged that way.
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

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"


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


def _decision(handler: QuarantineArtefactReadGuardHandler, project: Path, command: str) -> Decision:
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    return Decision(result.decision)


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
def test_a_glob_under_an_unknown_directory_is_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    assert _decision(handler, project, command) == Decision.DENY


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
        "cat $HOME/notes/*.md",
        "head -n 5 ${LOGDIR}/x*.log",
        "P=$(pwd) && cat $P/*",
    ],
)
def test_a_glob_under_an_unknown_directory_is_allowed_when_no_protected_file_exists(
    handler: QuarantineArtefactReadGuardHandler, empty_project: Path, command: str
) -> None:
    assert _decision(handler, empty_project, command) == Decision.ALLOW


def test_a_glob_under_an_unknown_directory_is_not_judged_without_an_index(
    handler: QuarantineArtefactReadGuardHandler,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(guard, "resolve_project_root", lambda: None)
    verdict = handler._bash_mention("cat $UNSET/*", handler._effective_globs(), str(tmp_path))
    assert verdict == guard._NOT_JUDGED_PATTERN
