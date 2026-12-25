"""A run whose operand only the shell can place, with no artefact to reach, is not denied (#988).

The program-operand judgement (GitHub #911) reads each path operand of a script or
program run as a tree the script may search. An operand holding a shell expansion
(``"$N"``, a loop variable) cannot be placed. When the project holds no quarantined
artefact at all, nothing could be reached whatever the operand names, so the run is
allowed with an advisory that the operand was not placed, as the owner's rule asks for
an unknown (it warns, never denies). With an artefact in the project the doubt is still
only a doubt, as is a placed folder that holds one (GitHub #1082). A redirect
target is written, never read, so it is never judged as an operand, placed or not.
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
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"


def _assert_reported(result: GatingResult) -> None:
    """Allowed, with an advisory that names the folder the artefact lies in."""
    assert result.decision == Decision.ALLOW
    assert result.context and "could NOT fully judge" in result.context[0]
    assert "CLAUDE" in result.context[0]


def _scripts(root: Path) -> None:
    """The scripts and folders the reported commands name, none holding an artefact."""
    for relative in ("bin/hooks-daemon", "scripts/test/run_offline.sh", "scan.sh"):
        script = root / relative
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
    fixtures = root / "untracked" / "scratch" / "qfx"
    fixtures.mkdir(parents=True)
    for name in ("t-a.sh", "t-b.sh"):
        (fixtures / name).write_text("echo ok\n")
    (root / "clean").mkdir()


@pytest.fixture
def empty_project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project holding no quarantined artefact anywhere."""
    _scripts(tmp_path)
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


@pytest.fixture
def project_with_artefact(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project whose plan folder holds a DETAIL artefact."""
    _scripts(tmp_path)
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / "topic-opus-security-DETAIL.md").write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


# The shapes #988 reports, each denied on 3.80.9 with no artefact anywhere.
_REPORTED_UNPLACEABLE = [
    'bin/hooks-daemon scratch new "$N" --purpose x',
    'scripts/test/run_offline.sh "$T"',
    'for f in untracked/scratch/qfx/t-*.sh; do bash "$f"; done',
]
_REPORTED_REDIRECTS = [
    "S=untracked/scratch/s1 && bin/hooks-daemon logs -n 200 > $S/logs.txt",
    'bin/hooks-daemon logs > "$S/logs.txt"',
]


@pytest.mark.parametrize("command", _REPORTED_UNPLACEABLE + _REPORTED_REDIRECTS)
def test_a_reported_run_with_no_artefact_anywhere_is_allowed(
    handler: QuarantineArtefactReadGuardHandler, empty_project: Path, command: str
) -> None:
    cwd = empty_project / "untracked" / "scratch" / "qfx"
    payload = _hook_input("Bash", {"command": command}, cwd=cwd)
    assert handler.handle(payload).decision == Decision.ALLOW


@pytest.mark.parametrize("command", _REPORTED_UNPLACEABLE)
def test_an_unplaced_operand_with_no_artefact_says_it_was_not_judged(
    handler: QuarantineArtefactReadGuardHandler, empty_project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=empty_project)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert result.context, "an operand that could not be placed is reported, not silently passed"
    assert "could NOT fully judge" in result.context[0]


@pytest.mark.parametrize(
    "command",
    [
        'bin/hooks-daemon logs > "$S/logs.txt"',
        "bin/hooks-daemon logs >> $S/logs.txt",
        'bash scan.sh clean 2> "$S/err.txt"',
        'bash scan.sh clean > "$S/out.txt" 2>&1',
        'bash scan.sh clean &> "$S/all.txt"',
        'bash scan.sh clean >"$S/out.txt"',
        f"bash scan.sh clean > {_PLAN}/out.txt",
    ],
)
def test_a_redirect_target_is_never_read_even_beside_an_artefact(
    handler: QuarantineArtefactReadGuardHandler, project_with_artefact: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project_with_artefact)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert not result.context, "a written file is not a doubt"


@pytest.mark.parametrize(
    "command",
    [
        'bash scan.sh "$D" x',
        'D=$(tool); bash scan.sh "$D" x',
        'bash scan.sh "$D" > "$S/out.txt"',
        'for f in untracked/scratch/qfx/t-*.sh; do bash "$f"; done',
    ],
)
def test_an_unplaced_operand_beside_an_artefact_is_a_doubt_not_a_deny(
    handler: QuarantineArtefactReadGuardHandler, project_with_artefact: Path, command: str
) -> None:
    """Owner rule 41: an unknown falls back to a warning. Only a proven reach denies."""
    payload = _hook_input("Bash", {"command": command}, cwd=project_with_artefact)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert result.context, "the operand that could not be placed is reported"
    assert "could NOT fully judge" in result.context[0]
    assert "$" in result.context[0], "the advisory names the operand it could not place"


@pytest.mark.parametrize(
    "command",
    [
        f"bash scan.sh {_PLAN} > out.txt",
        f'D={_PLAN}; bash scan.sh "$D" x',
        f'bash scan.sh "$D" {_PLAN}',
        f'bash scan.sh {_PLAN} "$D"',
        './scan.sh "$D" CLAUDE/Plan > "$S/out.txt"',
        # Shapes the guard cannot model.
        "bash scan.sh CLAUDE/Plan/@(00001-topic)",
        "HOME=$PWD/CLAUDE; bash scan.sh ~/Plan",
    ],
)
def test_a_folder_that_holds_an_artefact_is_reported_beside_a_doubt(
    handler: QuarantineArtefactReadGuardHandler, project_with_artefact: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project_with_artefact)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert result.context and "could NOT fully judge" in result.context[0]


@pytest.mark.parametrize(
    "command",
    [
        "bash scan.sh /proc/self/cwd",
        "./scan.sh /dev/fd/3",
    ],
)
def test_a_path_through_the_callers_own_view_still_fails_closed(
    handler: QuarantineArtefactReadGuardHandler, project_with_artefact: Path, command: str
) -> None:
    """The word check refuses such a path in any command, whoever reads it."""
    payload = _hook_input("Bash", {"command": command}, cwd=project_with_artefact)
    assert handler.handle(payload).decision == Decision.DENY


@pytest.mark.parametrize(
    "command",
    [
        "grep -i quarantine $S/logs.txt",
        "cat $S/logs.txt",
        "bash untracked/scratch/qfx/t-a.sh",
        "bin/hooks-daemon logs -n 200 > untracked/scratch/s1/logs.txt",
    ],
)
def test_the_reported_controls_stay_allowed_with_no_advisory(
    handler: QuarantineArtefactReadGuardHandler, empty_project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=empty_project)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert not result.context


#: GitHub #1023: about 100 plain words with no slash, one component past NAME_MAX.
_LONG_PROSE = " ".join(["one two three four five six seven eight nine ten"] * 10) + " end"


@pytest.mark.parametrize("fixture", ["empty_project", "project_with_artefact"])
def test_an_argument_too_long_to_be_a_file_name_is_allowed(
    handler: QuarantineArtefactReadGuardHandler, request: pytest.FixtureRequest, fixture: str
) -> None:
    root: Path = request.getfixturevalue(fixture)
    command = f"bin/hooks-daemon branch-reject request probe --reasons '{_LONG_PROSE}'"
    payload = _hook_input("Bash", {"command": command}, cwd=root)
    assert handler.handle(payload).decision == Decision.ALLOW
