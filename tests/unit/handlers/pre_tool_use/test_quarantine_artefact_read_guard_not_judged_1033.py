"""Plan 00672 cases 1 and 2 (GitHub #1033): a `cd` into a variable-named directory, and the advisory.

Case 1: `G=<literal> && cd $G/<dir> && ...; grep ... $G/<file>` (and its `;` and
`export` variants). G is a literal, so the guard substitutes it and JUDGES the
call: allowed, with no not-judged text. A relative read after a cd through a
literal is placed and denied when it names an artefact. After a cd into
a value the shell alone knows (`G=$(pwd)`) a file is judged by its name. The live
deny of #1033 needs the project's link-index state and is not a unit red: its
evidence is Plan 00672 Task 3.1's corpus comparison plus a client re-run.

Case 2: a script argument that begins with a variable the command assigned is judged
by that value (`<dir>/changed2.txt`), so no advisory names `$G/changed2.txt`.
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
_ARTEFACT = "topic-opus-security-DETAIL.md"
#: The rule of a real artefact deny (the reason names the matched glob, not the file).
_DENY_RULE = "R-QUARANTINE-ARTEFACT-READ"
#: The case the warning must name (case 1).
_CD_CASE = "a cd into a directory a variable names"
#: What a warning that did not fire says nothing of: the generic fail-closed cause.
_GIVE_UP_CAUSE = "a path in this call could not be placed"

_REPORTED_FORMS = [
    "G={g} && cd $G/clone && grep x $G/changed2.txt",
    "G={g}; cd $G/clone; grep x $G/changed2.txt",
    "export G={g} && cd $G/clone && grep x $G/changed2.txt",
    "export G={g}; cd $G/clone; grep x $G/changed2.txt",
]


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with a DETAIL artefact in a plan folder and a gate clone in scratch."""
    gate = tmp_path / "untracked" / "scratch" / "s1" / "gate"
    (gate / "clone").mkdir(parents=True)
    (gate / "changed2.txt").write_text("ok\n")
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / _ARTEFACT).write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _gate(root: Path) -> str:
    return str(root / "untracked" / "scratch" / "s1" / "gate")


def _said(handler: QuarantineArtefactReadGuardHandler, command: str, root: Path) -> tuple[str, str]:
    """The decision and everything the guard said (reason, guidance and context)."""
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=root))
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


class TestCase1CdIntoAVariableNamedDirectory:
    """The reported shape: allowed, with a warning that names the case and the literal."""

    @pytest.mark.parametrize("template", _REPORTED_FORMS)
    def test_the_reported_form_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, template: str
    ) -> None:
        """PASS now: the reported forms are not a deny in this unit fixture."""
        decision, said = _said(handler, template.format(g=_gate(project)), project)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("template", _REPORTED_FORMS)
    def test_a_known_literal_is_judged_not_warned_about(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, template: str
    ) -> None:
        """PASS now: G is a literal, so the call is judgeable; no not-judged noise is added."""
        _decision, said = _said(handler, template.format(g=_gate(project)), project)
        assert _GIVE_UP_CAUSE not in said, said
        assert _CD_CASE not in said, said

    def test_a_relative_read_after_a_cd_through_a_literal_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """Placement proof: `G=<plan dir> && cd $G && cat <basename>` reads the artefact.

        If this ALLOWs on the current code it is a silent fail-open, worse than the
        live deny of #1033, and is the headline red of Task 1.1.
        """
        command = f"G={project / _PLAN} && cd $G && cat {_ARTEFACT}"
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said

    @pytest.mark.parametrize("name", ["changed2.txt", _ARTEFACT])
    def test_a_read_after_a_cd_into_an_unknown_value_is_judged_by_its_name(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, name: str
    ) -> None:
        """Wherever the shell stands, the name says whether the file is an artefact."""
        decision, said = _said(handler, f"G=$(pwd) && cd $G/clone && grep x {name}", project)
        assert decision == (Decision.DENY if name == _ARTEFACT else Decision.ALLOW), said
        assert _CD_CASE not in said, said
        assert _GIVE_UP_CAUSE not in said, said

    @pytest.mark.parametrize("template", _REPORTED_FORMS)
    def test_a_literal_artefact_path_after_the_same_cd_is_still_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, template: str
    ) -> None:
        """Inverse safety, PASS now: a literal artefact wins over the not-judged warning."""
        command = template.format(g=_gate(project)).replace(
            "$G/changed2.txt", str(project / _PLAN / _ARTEFACT)
        )
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said
        assert _GIVE_UP_CAUSE not in said, said

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("cat $UNSET_DIR/" + _ARTEFACT, Decision.DENY),
            ("grep x $UNSET_DIR/changed2.txt", Decision.ALLOW),
            ("G=$(pwd) && grep x $G/changed2.txt", Decision.ALLOW),
            ("G=$(pwd) && cat $G/" + _ARTEFACT, Decision.DENY),
        ],
    )
    def test_the_passing_unknown_variable_forms_stay(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project: Path,
        command: str,
        expected: str,
    ) -> None:
        """Regression, PASS now: the earlier fix's four forms (unset and `$(pwd)`, both ways)."""
        decision, said = _said(handler, command, project)
        assert decision == expected, said

    def test_a_cd_then_a_literal_assignment_stays_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """Regression, PASS now: the fifth passing form, `cd <dir> && G=<lit> && ... > $G/out`."""
        gate = _gate(project)
        command = f"cd {gate}/clone && G={gate} && python3 q.py > $G/out.txt 2>&1; cat $G/out.txt"
        decision, said = _said(handler, command, project)
        assert decision == Decision.ALLOW, said


class TestCase2ScriptArgumentAdvisorySubstitutesTheLiteral:
    """A program run handed `$G/<file>` where `G` holds a literal: the value is judged."""

    def test_an_assigned_path_is_judged_so_no_advisory_names_it(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """`G` is a literal, so the argument is placed; an artefact there is denied."""
        gate = _gate(project)
        command = f"G={gate} && python3 q.py $G/changed2.txt"
        decision, said = _said(handler, command, project)
        assert decision == Decision.ALLOW, said
        assert "`$G/changed2.txt`" not in said
        command = f"G={project / _PLAN} && python3 q.py $G/{_ARTEFACT}"
        assert _said(handler, command, project)[0] == Decision.DENY

    def test_an_unknown_variable_stays_named_as_a_variable(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """Inverse, PASS now: a value only the shell knows is not invented."""
        command = "G=$(pwd) && python3 q.py $G/changed2.txt"
        decision, said = _said(handler, command, project)
        assert decision == Decision.ALLOW, said
        assert "$G/changed2.txt" in said

    def test_a_literal_artefact_argument_is_still_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """Inverse safety, PASS now: the same program run handed a literal artefact path."""
        command = f"G={_gate(project)} && python3 q.py {project / _PLAN / _ARTEFACT}"
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
