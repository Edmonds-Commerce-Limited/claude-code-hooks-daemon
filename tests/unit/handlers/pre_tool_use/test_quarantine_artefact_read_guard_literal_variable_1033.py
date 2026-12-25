"""A variable assigned a literal path earlier in the command is placed (GitHub #1033, part 2).

`G=<dir> && cd $G/clone && ... > $G/out.txt; grep x $G/out.txt` names only paths
the command itself pins. The report had the quarantine guard give a fail-closed
give-up deny on it. A value only the running shell knows (a substitution, the
environment) is still a doubt.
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
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with a DETAIL artefact in a plan folder and a gate clone in scratch."""
    gate = tmp_path / "untracked" / "scratch" / "s1" / "gate"
    (gate / "clone" / "scripts" / "qa").mkdir(parents=True)
    (gate / "clone" / "scripts" / "qa" / "llm_qa.py").write_text("print(1)\n")
    (gate / "changed2.txt").write_text("ok\n")
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / "topic-opus-security-DETAIL.md").write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _gate(root: Path) -> str:
    return str(root / "untracked" / "scratch" / "s1" / "gate")


def test_the_reported_command_is_allowed(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = (
        f"G={_gate(project)} && cd $G/clone && python3 scripts/qa/llm_qa.py --resume changed "
        '> $G/changed2.txt 2>&1; grep -E "passed|failed" $G/changed2.txt'
    )
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command_template",
    [
        "G={gate} && grep x $G/changed2.txt",
        'G={gate}; grep x "$G/changed2.txt"',
        "G={gate} && cat ${{G}}/changed2.txt",
        "G={gate}; cd $G/clone; ls; grep x $G/changed2.txt",
        "export G={gate} && cd $G/clone && ls; grep x $G/changed2.txt",
    ],
)
def test_a_literal_variable_is_placed(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command_template: str
) -> None:
    command = command_template.format(gate=_gate(project))
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.ALLOW


def test_a_literal_variable_that_reaches_the_artefact_is_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = f"P={project / _PLAN} && cat $P/topic-opus-security-DETAIL.md"
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.DENY


@pytest.mark.parametrize(
    "command",
    [
        "G=$(pwd) && grep x $G/changed2.txt",
        "grep x $UNSET_DIR/changed2.txt",
    ],
)
def test_an_unknown_directory_cannot_make_a_plain_name_an_artefact(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    """The file read is `changed2.txt` wherever the directory is, so nothing is in doubt."""
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "G=$(pwd) && cat $G/topic-opus-security-DETAIL.md",
        "cat $UNSET_DIR/topic-opus-security-DETAIL.md",
    ],
)
def test_an_artefact_name_in_an_unknown_directory_is_still_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.DENY


def test_a_literal_variable_is_placed_without_a_doubt(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = f"G={_gate(project)} && grep x $G/changed2.txt"
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=project))
    assert result.decision == Decision.ALLOW
    assert not result.context, "a value the command pins is placed, so there is no doubt"
