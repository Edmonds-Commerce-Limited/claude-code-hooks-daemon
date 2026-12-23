"""The two states of a command's variables (GitHub #1033).

``succeeded`` is every `&&` step having run; ``failed`` is some conditional step
not having run, where a variable only that step set is unknown.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.shell_segmentation import (
    expand_known_variables,
    known_variables,
    variable_states,
)


class TestAStandaloneAssignmentPersists:
    @pytest.mark.parametrize(
        "command",
        [
            "out=a; cat $out",
            "out=a && cat $out",
            "export out=a; cat $out",
            "export -x out=a; cat $out",
            "readonly out=a; cat $out",
            "declare out=a; cat $out",
            "typeset -g out=a; cat $out",
            "local out=a; cat $out",
        ],
    )
    def test_it_holds_in_both_states(self, command: str) -> None:
        states = variable_states(command)
        assert states.succeeded == {"out": "a"}
        assert states.failed == {"out": "a"}
        assert known_variables(command) == {"out": "a"}


class TestAnAssignmentAfterAChainStepHoldsOnlyWhereTheStepRan:
    def test_it_persists_past_a_semicolon_in_the_all_succeeded_state(self) -> None:
        states = variable_states("cd sub && out=a; cat $out")
        assert states.succeeded == {"out": "a"}
        assert states.failed == {}
        assert states.guards == {"out": "cd sub"}

    def test_a_single_value_consumer_does_not_take_it(self) -> None:
        assert known_variables("cd sub && out=a; cat $out") == {}

    def test_a_single_value_consumer_takes_it_inside_its_own_chain(self) -> None:
        assert known_variables("cd sub && out=a && cat $out") == {"out": "a"}

    def test_the_guard_names_every_step_before_it(self) -> None:
        states = variable_states("true && cd sub && out=a; cat $out")
        assert states.guards == {"out": "true && cd sub"}


class TestEveryOtherWayANameIsSetMakesItUnknown:
    @pytest.mark.parametrize(
        "command",
        [
            "out=a; out+=b; cat $out",
            "read out; cat $out",
            "for out in a b; do cat $out; done",
            "printf -v out x; cat $out",
            "mapfile out < f; cat $out",
            "readarray out < f; cat $out",
            "getopts ab out; cat $out",
            "out=a; unset out; cat $out",
            "out=$(pwd); cat $out",
            "out=a; f() { out=b; }; f; cat $out",
            "declare -n out=other; cat $out",
            "export out=a other; cat $out",
        ],
    )
    def test_the_name_is_in_neither_state(self, command: str) -> None:
        states = variable_states(command)
        assert "out" not in states.succeeded
        assert "out" not in states.failed

    @pytest.mark.parametrize(
        "command",
        [
            "out=a cmd; cat $out",
            "( out=a ); cat $out",
            "echo | out=a; cat $out",
            "echo $(out=a); cat $out",
        ],
    )
    def test_a_prefix_or_subshell_assignment_is_scoped(self, command: str) -> None:
        assert "out" not in variable_states(command).succeeded

    def test_an_assignment_after_a_fallback_is_unknown(self) -> None:
        assert "out" not in variable_states("false || out=a; cat $out").succeeded


class TestExpandKnownVariables:
    def test_a_known_name_is_spelled_out(self) -> None:
        assert expand_known_variables("cat $P/x ${P}/y", {"P": "/d"}) == "cat /d/x /d/y"

    def test_a_name_that_is_a_whole_quoted_word_is_written_unquoted(self) -> None:
        assert expand_known_variables('cat "$P"/*', {"P": "/d"}) == "cat /d/*"

    def test_an_unknown_name_and_an_unsplittable_value_stay(self) -> None:
        assert expand_known_variables("cat $Q $P", {"P": "a b"}) == "cat $Q $P"
