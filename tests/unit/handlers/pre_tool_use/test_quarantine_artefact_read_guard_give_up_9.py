"""Plan 00672 case 9: the quarantine guard's give-up deny on a worktree-add shape.

A ``bash -c`` body that assigns literal paths, runs ``git worktree add --detach $R <sha>``,
``cd $R`` and then makes a recursive read (``grep -rn foo $R``, ``diff -r $G/a $G/b``) is
denied "a path in this call could not be placed" with no artefact named. ``$R`` and ``$G``
are literals the body assigned, but the directory ``$R`` names does not exist until the add
runs, so the guard cannot walk it. The rule is that a command the guard could not judge is
ALLOWED with a not-judged warning naming the case; the same shape with a literal
artefact-glob path is still denied.

Probed on the current line: a plain (non-recursive) read in the same body is already
allowed, so those forms are not reds here.

Fixtures reuse ``test_quarantine_artefact_read_guard`` and build the plan folder and
artefact in ``tmp_path``.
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
_DENY_RULE = "R-QUARANTINE-ARTEFACT-READ"
_GIVE_UP_CAUSE = "a path in this call could not be placed"
_SHA = "0123456789abcdef0123456789abcdef01234567"

#: Recursive reads whose root a worktree add has not created yet, so none can be walked.
_UNPLACED_READS = {
    "grep-r-root": "grep -rn foo $R",
    "diff-r-roots": "diff -r $G/a $G/b",
}


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with a DETAIL artefact in a plan folder and an empty gate directory."""
    (tmp_path / "untracked" / "scratch" / "s1" / "gate").mkdir(parents=True)
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / _ARTEFACT).write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _said(handler: QuarantineArtefactReadGuardHandler, command: str, root: Path) -> tuple[str, str]:
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=root))
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


def _body(root: Path, read: str) -> str:
    """The reported shape: literal assignments, a detached worktree add, a cd, then a read."""
    gate = root / "untracked" / "scratch" / "s1" / "gate"
    return f"G={gate}; R=$G/wt; git worktree add --detach $R {_SHA}; cd $R; {read}"


def _bash_c(body: str) -> str:
    return f"bash -c '{body}'"


class TestTheWorktreeAddShapeIsAllowedWithAWarning:
    @pytest.mark.parametrize("read", _UNPLACED_READS.values(), ids=_UNPLACED_READS.keys())
    def test_the_bash_c_body_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, read: str
    ) -> None:
        """RED now: denied 'a path in this call could not be placed', no artefact named."""
        decision, said = _said(handler, _bash_c(_body(project, read)), project)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("read", _UNPLACED_READS.values(), ids=_UNPLACED_READS.keys())
    def test_the_same_chain_without_bash_c_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, read: str
    ) -> None:
        """RED now: the unwrapped chain of the same words is the same give-up deny."""
        decision, said = _said(handler, _body(project, read), project)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("read", _UNPLACED_READS.values(), ids=_UNPLACED_READS.keys())
    def test_the_verdict_never_claims_the_give_up_cause(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, read: str
    ) -> None:
        """RED now: the message is the give-up deny; a warning names the case instead."""
        _decision, said = _said(handler, _bash_c(_body(project, read)), project)
        assert _GIVE_UP_CAUSE not in said, said

    @pytest.mark.parametrize(
        "read",
        ["cat $R/notes.txt", "ls CLAUDE/Plan", "git log --oneline -n 3"],
        ids=["cat", "ls", "log"],
    )
    def test_a_plain_read_in_the_same_body_stays_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, read: str
    ) -> None:
        """Regression, PASS now: only the recursive reads are given up on."""
        decision, said = _said(handler, _bash_c(_body(project, read)), project)
        assert decision == Decision.ALLOW, said


class TestALiteralArtefactPathInTheSameShapeIsStillDenied:
    """Inverse safety, PASS now: a literal artefact path in the shape is denied by its own rule."""

    def test_a_literal_artefact_glob_recursive_read_after_the_cd_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        read = f"grep -rn foo {project / _PLAN}"
        decision, said = _said(handler, _bash_c(_body(project, read)), project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said

    def test_a_literal_recursive_read_beside_an_unplaced_one_is_the_literals_own_deny(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        read = f"grep -rn foo $R; grep -rn foo {project / _PLAN}"
        decision, said = _said(handler, _bash_c(_body(project, read)), project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said
        assert _GIVE_UP_CAUSE not in said, said

    def test_a_literal_artefact_read_before_the_shape_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        command = f"cat {project / _PLAN / _ARTEFACT}; " + _bash_c(
            _body(project, "grep -rn foo $R")
        )
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said
        assert _GIVE_UP_CAUSE not in said, said

    def test_the_bare_literal_read_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        decision, said = _said(handler, f"cat {project / _PLAN / _ARTEFACT}", project)
        assert decision == Decision.DENY, said


class TestFindingALiteralReadInsideBashCIsNotJudged:
    """Probe finding, RED now: a literal artefact `cat` inside a `bash -c` body is ALLOWED.

    The same read written plain is denied, and a recursive read of the plan folder inside
    the body is denied, so only a non-recursive literal read inside `bash -c '...'` slips
    through. The literal-path deny must hold in the wrapped shape too.
    """

    def test_a_wrapped_literal_artefact_cat_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        command = _bash_c(_body(project, f"cat {project / _PLAN / _ARTEFACT}"))
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said


class TestEveryShellBodyIsJudgedLikeTopLevel:
    """The body of a shell ``-c`` is judged for a literal artefact read as top level is."""

    @pytest.mark.parametrize("verb", ["cat", "head -n 3", "tail", "less", "grep foo", "awk 1"])
    def test_each_revealing_verb_inside_bash_c_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, verb: str
    ) -> None:
        command = _bash_c(f"{verb} {project / _PLAN / _ARTEFACT}")
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said

    @pytest.mark.parametrize("shell", ["sh", "dash", "zsh", "ksh", "/bin/bash", "bash -x"])
    def test_each_shell_inside_c_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, shell: str
    ) -> None:
        command = f"{shell} -c 'cat {project / _PLAN / _ARTEFACT}'"
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said

    def test_a_cluster_flag_and_a_wrapper_are_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        command = f"sudo bash -lc 'cat {project / _PLAN / _ARTEFACT}'"
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said

    def test_a_shell_inside_a_shell_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        inner = f"cat {project / _PLAN / _ARTEFACT}"
        command = f"bash -c \"bash -c '{inner}'\""
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said

    def test_a_double_quoted_body_after_other_statements_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        command = f'echo hi && bash -c "cat {project / _PLAN / _ARTEFACT}"'
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said

    def test_a_body_that_names_no_artefact_stays_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        command = _bash_c(f"cat {project / _PLAN / 'topic-opus-security-SUMMARY.md'}")
        decision, said = _said(handler, command, project)
        assert decision == Decision.ALLOW, said
