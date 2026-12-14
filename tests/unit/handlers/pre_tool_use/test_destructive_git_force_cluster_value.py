"""A short option that takes a value consumes the rest of its cluster.

`git checkout -bfeature` creates the branch `feature`: the `f` is part of the name, not
the force flag. The force checks for checkout and switch read a cluster only up to the
first letter that takes a value (`b`/`B` for checkout, `c`/`C` for switch).
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _denied(handler: DestructiveGitHandler, command: str) -> bool:
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "session_id": "test",
    }
    if not handler.matches(hook_input):
        return False
    return handler.handle(hook_input).decision is not Decision.ALLOW


class TestForceStillRefused:
    @pytest.mark.parametrize(
        "command",
        [
            "git checkout -f",
            "git checkout -f main",
            "git checkout -fb x",
            "git checkout --force",
            "git checkout -qf main",
            "git switch -f x",
            "git switch -fc x",
            "git switch --force x",
            "git switch --discard-changes x",
        ],
    )
    def test_real_force_is_refused(self, handler: DestructiveGitHandler, command: str) -> None:
        assert _denied(handler, command)


class TestValueLetterSwallowsF:
    @pytest.mark.parametrize(
        "command",
        [
            "git checkout -bfeature",
            "git checkout -b feature",
            "git checkout -bfoo",
            "git checkout -Bfoo",
            "git switch -cfixC",
            "git switch -c fix",
            "git checkout -qbfoo",
            "git checkout -Bf",
            "git switch -Cf",
            "git switch -qcfix",
        ],
    )
    def test_f_inside_a_branch_name_is_allowed(
        self, handler: DestructiveGitHandler, command: str
    ) -> None:
        assert not _denied(handler, command)


class TestNoValueLetterBeforeTheValueLetter:
    """A letter that takes no value does not end the cluster, so a later `f` still forces."""

    @pytest.mark.parametrize("command", ["git checkout -mf x", "git checkout -pf"])
    def test_force_after_a_no_value_letter_is_refused(
        self, handler: DestructiveGitHandler, command: str
    ) -> None:
        assert _denied(handler, command)
