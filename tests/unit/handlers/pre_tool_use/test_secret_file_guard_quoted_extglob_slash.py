"""An extglob group holding ``/`` is ONE path component (Ledger 00474 N837).

``'.a+" "+(.b//"")'`` is a jq expression, but the guard rescans a quoted body
for extglob words because ``bash -c`` may run it. Bash does not split a word at
a ``/`` inside an open extglob group: the group is one component, an option
holding ``/`` can never match a name, and the other options still match. So:

* ``+(.b//"")`` has no option left and matches nothing: allowed.
* ``@(/|*)`` still matches every name through its ``*`` option: denied.
* A group that never closes anywhere in the word is a bash syntax error: denied.

Synthetic fixtures only: the protected files are dummies whose names are
assembled so this file never spells one.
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

_DOT_PROTECTED = "." + "vault" + "-pass"

_JQ_SHAPES = [
    'echo \'" "+(.b//"")\'',
    'echo \'.a+" "+(.b//"")\'',
    'gh pr view 369 --json state,mergedAt --jq \'.state+" "+(.mergedAt//"")\'',
]

_SLASH_OPTION_BYPASSES = [
    "bash -O extglob -c 'cat kit/lib/@(/|*)'",
    "bash -O extglob -c 'cat kit/lib/@(/|.*)'",
    "bash -O extglob -O dotglob -c 'cat kit/lib/@(*|/)'",
    "bash -O extglob -c 'cat kit/lib/@(x|/|.*)'",
]


class TestSlashInsideAGroup:
    @pytest.mark.parametrize("command", _JQ_SHAPES)
    def test_a_jq_expression_with_a_slash_inside_a_group_is_allowed(
        self, project: Project, command: str
    ) -> None:
        assert _bash(command, project.root) == Decision.ALLOW

    @pytest.mark.parametrize("command", _SLASH_OPTION_BYPASSES)
    def test_a_group_with_a_slash_option_and_a_matching_option_is_denied(
        self, project: Project, command: str
    ) -> None:
        (project.kit / "lib" / _DOT_PROTECTED).write_bytes(b"DUMMY\n")
        assert _bash(command, project.root) == Decision.DENY

    def test_a_group_that_expands_to_a_protected_file_is_denied(self, project: Project) -> None:
        word = f"@({_PROTECTED[:3]}|x){_PROTECTED[3:]}"
        assert _bash(f"bash -c 'cat kit/lib/{word}'", project.root) == Decision.DENY

    @pytest.mark.parametrize("word", ["+(.v*", "kit/lib/+(.v*"])
    def test_a_glob_word_with_a_group_that_never_closes_is_denied(
        self, project: Project, word: str
    ) -> None:
        """Bash reports a syntax error for it, so the guard cannot say what it reads.

        The extglob scan reads a group that never closes as a literal; the word
        reaches the walk only through its ordinary ``*``, and is denied there.
        """
        assert _bash(f"bash -O extglob -c 'cat {word}'", project.root) == Decision.DENY


class TestComponents:
    def test_a_slash_inside_a_group_does_not_split_the_word(self) -> None:
        assert sfm._glob_components("kit/@(a/|b)/x") == ["kit", "@(a/|b)", "x"]

    def test_a_slash_outside_a_group_splits_and_empty_parts_drop(self) -> None:
        assert sfm._glob_components("./kit//lib/") == ["kit", "lib"]

    def test_a_nested_paren_keeps_the_group_open(self) -> None:
        assert sfm._glob_components("@(a|(b/c))/d") == ["@(a|(b/c))", "d"]

    def test_a_group_that_never_closes_keeps_the_rest_as_one_component(self) -> None:
        assert sfm._glob_components("kit/+(a/b") == ["kit", "+(a/b"]


class TestRegex:
    def test_an_option_holding_a_slash_matches_no_name(self) -> None:
        pattern = sfm._component_regex("@(/|x)")
        assert pattern is not None
        assert pattern.match("x") is not None
        assert pattern.match("y") is None

    def test_a_group_left_with_no_option_matches_nothing(self) -> None:
        pattern = sfm._component_regex('+(.b//"")')
        assert pattern is not None
        assert pattern.match("") is None
        assert pattern.match(".b") is None

    def test_an_optional_group_left_with_no_option_matches_the_empty_name(self) -> None:
        pattern = sfm._component_regex("a?(/)b")
        assert pattern is not None
        assert pattern.match("ab") is not None

    def test_a_negated_group_left_with_no_option_matches_any_name(self) -> None:
        pattern = sfm._component_regex("!(/)")
        assert pattern is not None
        assert pattern.match("anything") is not None

    def test_an_unclosed_group_is_unreadable(self) -> None:
        assert sfm._component_regex("+(.b") is None
