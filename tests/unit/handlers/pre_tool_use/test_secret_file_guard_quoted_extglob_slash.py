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

# An escaped or quoted paren is a literal: it does not close the group.
_ESCAPED_PAREN_BYPASSES = [
    "bash -O extglob -c 'cat kit/lib/@(x\\)/|*)'",
    "bash -O extglob -c 'cat kit/lib/@(x\\)/|.*)'",
    "bash -O extglob -c 'cat kit/lib/@(x\")\"/|*)'",
    "bash -O extglob -c \"cat kit/lib/@(x')'/|.*)\"",
    # A `bash -c` body built from adjacent quoted pieces is one word, not each piece alone.
    "bash -O extglob -c 'cat kit/lib/@(x'\"'\"')'\"'\"'/|.*)'",
    # Round 3: inside double quotes a backslash before a paren is a literal backslash.
    "bash -O extglob -c 'cat kit/lib/@(x\"\\)\"/|*)'",
    "bash -O extglob -c 'cat kit/lib/@(x\"\\)\"/|.*)'",
    "bash -O extglob -c 'cat kit/lib/@(\"\\)/\"|.*)'",
]

# raw group -> canonical form: a literal syntax character is written with a backslash.
_CANONICAL_FORMS = [
    ("@(a|b)", "@(a|b)"),
    ("@(x\\)/|*)", "@(x\\)/|*)"),
    ('@(x"\\)"/|*)', "@(x\\\\\\)/|*)"),
    ("@('a)b'|c)", "@(a\\)b|c)"),
    ('@("a|b")', "@(a\\|b)"),
    ("@($'a)b'|c)", "@(a\\)b|c)"),
    ("@($'a\\n'|c)", "@($|c)"),
    ('@("$x"|c)', "@($x|c)"),
    ("@(`x`|c)", "@($x$|c)"),
    ("@('abc", "@($"),
    ('@("abc', "@(abc$"),
    ('@("a\\$b")', "@(a\\$b)"),
]

# The reviewer's other shapes: all still denied.
_OTHER_DENIED = [
    "bash -O extglob -c 'cat kit/lib/!(/)'",
    "bash -O extglob -c 'cat kit/lib/.!(/)'",
    "bash -O extglob -c 'cat kit/lib/!(x|/)'",
    "bash -O extglob -c 'cat kit/lib/@([)]/|*)'",
    "bash -O extglob -c 'cat kit/lib/@(\\/|.*)'",
    "bash -O extglob -c 'cat kit/lib/@(\"/\"|.*)'",
    "bash -O extglob -c 'cat kit/lib/@(@(a|b)|*)'",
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

    @pytest.mark.parametrize("command", _ESCAPED_PAREN_BYPASSES + _OTHER_DENIED)
    def test_an_escaped_paren_or_another_unreadable_group_is_denied(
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


class TestCanonicalForm:
    @pytest.mark.parametrize(("raw", "canonical"), _CANONICAL_FORMS)
    def test_a_group_is_written_with_each_literal_syntax_character_escaped(
        self, raw: str, canonical: str
    ) -> None:
        assert sfm._canonical_group(raw) == canonical


class TestComponents:
    def test_a_slash_inside_a_group_does_not_split_the_word(self) -> None:
        assert sfm._glob_components("kit/@(a/|b)/x") == ["kit", "@(a/|b)", "x"]

    def test_a_slash_outside_a_group_splits_and_empty_parts_drop(self) -> None:
        assert sfm._glob_components("./kit//lib/") == ["kit", "lib"]

    def test_a_nested_paren_keeps_the_group_open(self) -> None:
        assert sfm._glob_components("@(a|(b/c))/d") == ["@(a|(b/c))", "d"]

    def test_an_escaped_paren_does_not_close_the_group(self) -> None:
        assert sfm._glob_components("kit/@(x\\)/|*)/y") == ["kit", "@(x\\)/|*)", "y"]

    def test_a_bracketed_paren_does_not_close_the_group(self) -> None:
        assert sfm._glob_components("@([)]/|*)/y") == ["@([)]/|*)", "y"]

    def test_a_group_that_never_closes_keeps_the_rest_as_one_component(self) -> None:
        assert sfm._glob_components("kit/+(a/b") == ["kit", "+(a/b"]


class TestRegex:
    def test_an_option_holding_a_slash_matches_no_name(self) -> None:
        pattern = sfm._component_regex("@(/|x)")
        assert pattern is not None
        assert pattern.match("x") is not None
        assert pattern.match("y") is None

    def test_a_group_left_with_no_option_matches_nothing(self) -> None:
        """The word reaches here dequoted, so ``""`` is already gone."""
        pattern = sfm._component_regex("+(.b//)")
        assert pattern is not None
        assert pattern.match("") is None
        assert pattern.match(".b") is None

    def test_a_group_holding_an_expansion_matches_any_name(self) -> None:
        pattern = sfm._component_regex("@(a$)")
        assert pattern is not None
        assert pattern.match("anything") is not None
        assert pattern.match(".dot") is not None

    def test_an_optional_group_left_with_no_option_matches_the_empty_name(self) -> None:
        pattern = sfm._component_regex("a?(/)b")
        assert pattern is not None
        assert pattern.match("ab") is not None

    def test_a_negated_group_left_with_no_option_matches_any_name(self) -> None:
        pattern = sfm._component_regex("!(/)")
        assert pattern is not None
        assert pattern.match("anything") is not None

    def test_a_group_holding_an_escaped_paren_matches_any_name(self) -> None:
        pattern = sfm._component_regex("@(x\\)/|*)")
        assert pattern is not None
        assert pattern.match("anything") is not None
        assert pattern.match(".dot") is not None

    def test_an_escaped_slash_option_matches_no_name(self) -> None:
        pattern = sfm._component_regex("@(\\/)")
        assert pattern is not None
        assert pattern.match("anything") is None

    def test_a_literal_character_is_escaped_in_the_regex(self) -> None:
        pattern = sfm._component_regex("@(a\\)b|c\\|d)")
        assert pattern is not None
        assert pattern.match("a)b") is not None
        assert pattern.match("c|d") is not None
        assert pattern.match("ab") is None
        assert pattern.match("c") is None

    def test_a_bracket_option_with_a_slash_widens_instead_of_dropping(self) -> None:
        pattern = sfm._component_regex("@([/x])")
        assert pattern is not None
        assert pattern.match("x") is not None

    def test_an_unclosed_group_is_unreadable(self) -> None:
        assert sfm._component_regex("+(.b") is None
