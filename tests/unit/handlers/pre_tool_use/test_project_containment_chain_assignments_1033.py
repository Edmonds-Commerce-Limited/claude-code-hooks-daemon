"""An assignment made after a command in an `&&` chain is judged (GitHub #1033, remaining case).

Two states are read: every `&&` step ran, and some conditional step did not. Only the
first decides a deny; the second is an advisory that names the step and the path.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.test_project_containment import (
    _bash,
    _project_root,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)

_ = (_project_root, _reset_disclosure_tracker, handler)

_NOT_JUDGED = "not known until the command runs"
_LITERAL_ADVICE = "assign it a literal"


def _verdict(handler: ProjectContainmentHandler, command: str) -> tuple[Decision, str]:
    result = handler.handle(_bash(command, cwd="/repo"))
    return Decision(result.decision), "\n".join(result.context)


class TestWhatTheAllSucceededStateDecides:
    @pytest.mark.parametrize(
        "command",
        [
            'cd /repo && out=../o.txt; printf x > "$out"',
            'export out=../o.txt; printf x > "$out"',
            'readonly out=../o.txt; printf x > "$out"',
            'true && out=../o.txt; printf x > "$out"',
            "cd /tmp && true; printf x > ../f",
        ],
    )
    def test_an_out_of_root_write_is_denied(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        decision, _advisory = _verdict(handler, command)
        assert decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'cd /repo && out=untracked/scratch/o.txt; printf x > "$out"',
            'export out=untracked/scratch/o.txt; printf x > "$out"',
        ],
    )
    def test_an_in_root_value_is_allowed_without_the_literal_advice(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        decision, advisory = _verdict(handler, command)
        assert decision == Decision.ALLOW
        assert _LITERAL_ADVICE not in advisory


class TestTheFailureStateOnlyAdvises:
    def test_an_assignment_after_a_cd_that_may_not_run_names_the_cd(
        self, handler: ProjectContainmentHandler
    ) -> None:
        command = 'cd sub && out=../o.txt; printf x > "$out"'
        decision, advisory = _verdict(handler, command)
        assert decision == Decision.ALLOW
        assert "cd sub" in advisory
        assert "$out" in advisory
        assert _LITERAL_ADVICE not in advisory

    def test_a_relative_write_after_a_cd_that_may_not_run_is_denied_where_it_lands_outside(
        self, handler: ProjectContainmentHandler
    ) -> None:
        decision, _advisory = _verdict(handler, "cd sub && make; cp x ../y")
        assert decision == Decision.DENY

    def test_one_advisory_line_per_doubt_not_per_target(
        self, handler: ProjectContainmentHandler
    ) -> None:
        one = 'cd sub && a=../a; printf x > "$a"'
        two = 'cd sub && a=../a; printf x > "$a"; printf y > "$a.2"'
        decision, advisory = _verdict(handler, two)
        assert decision == Decision.ALLOW
        assert advisory.count("if `") == _verdict(handler, one)[1].count("if `")


class TestEveryOtherWayANameIsSetIsUnknown:
    @pytest.mark.parametrize(
        "command",
        [
            'out=a; out+=x; printf x > "$out"',
            'read out; printf x > "$out"',
            'unset out; printf x > "$out"',
            'for out in a b; do :; done; printf x > "$out"',
            'out=../o.txt cmd; printf x > "$out"',
            '( out=../o.txt ); printf x > "$out"',
        ],
    )
    def test_the_target_is_not_judged(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        decision, advisory = _verdict(handler, command)
        assert decision == Decision.ALLOW
        assert _NOT_JUDGED in advisory
