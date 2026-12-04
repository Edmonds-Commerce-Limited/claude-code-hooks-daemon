"""A quoted jq expression that reads as an extglob group split by ``//`` (Ledger N8xx).

``'.a+" "+(.b//"")'`` is a jq expression, but the guard rescans a quoted body
for extglob words because ``bash -c`` may run it. The word's ``/`` splits it
into components, and the first (``+(.b``) holds a group that never closes.
That component used to be unreadable, which raised an incomplete-scan error
and denied a harmless read-only command. An unclosed group is now read as
any name, the wide reading, so the word is judged against the protected
globs like any other and only a real match denies.

Synthetic fixtures only: the protected file is a dummy whose name is assembled
so this file never spells one.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_n720_plain_defects import (
    _PROTECTED,
    Project,
    _bash,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

__all__ = ["project"]

_JQ_SHAPES = [
    'echo \'" "+(.b//"")\'',
    'echo \'.a+" "+(.b//"")\'',
    'gh pr view 369 --json state,mergedAt --jq \'.state+" "+(.mergedAt//"")\'',
]


class TestUnclosedGroupFromSlash:
    @pytest.mark.parametrize("command", _JQ_SHAPES)
    def test_a_jq_expression_with_a_slash_inside_a_group_is_allowed(
        self, project: Project, command: str
    ) -> None:
        assert _bash(command, project.root) == Decision.ALLOW

    def test_an_unclosed_group_is_read_as_any_name(self) -> None:
        pattern = sfm._component_regex("+(.b")
        assert pattern.match("anything") is not None

    def test_a_group_that_can_expand_to_a_protected_file_is_still_denied(
        self, project: Project
    ) -> None:
        word = f"@({_PROTECTED[:3]}|x){_PROTECTED[3:]}"
        assert _bash(f"bash -c 'cat kit/lib/{word}'", project.root) == Decision.DENY

    def test_a_slash_split_group_reaching_a_protected_file_is_still_denied(
        self, project: Project
    ) -> None:
        """The group opens in one component and its protected name sits in the next."""
        word = f"+(zz//)kit/lib/{_PROTECTED}"
        assert _bash(f"bash -c 'cat {word}'", project.root) == Decision.DENY
