"""Which characters of an ``awk`` program are operators and no file pattern."""

import time

import pytest

from claude_code_hooks_daemon.utils.awk_code import awk_code_offsets, without_choosing_bars
from tests.load_scaling import scaled_cpu_seconds

_OPERATORS = {
    "awk '{ print ($1 > 5 ? 1 : 0) }' f": 1,
    'x=$(awk \'{ print ($1 > 5 ? "hot" : "ok") }\' f)': 1,
    "x=\"$(awk '{ print ($1 > 5 ? 1 : 0) }' f)\"": 1,
    "x=`awk '{ print $1 * 2 }' f`": 1,
    "awk -v l=\"$load\" -v m=18 'BEGIN { print (l > m ? 1 : 0) }'": 1,
    "awk -F: '{ print $2 * $3 }' f": 1,
    "if awk 'BEGIN { exit (a > 18) ? 0 : 1 }'; then echo stop; fi": 1,
    "while true; do gawk '{ n[$1] = n[$1] * 2 }' f; done": 3,
    'awk \'{ print ($1 / 100 > 5 ? "a" : "b") }\' f': 1,
    "uptime | awk '{ print ($1 > 5 ? 1 : 0) }'": 1,
}

_NOT_READ_AS_CODE = {
    "a-pattern-in-a-string": "awk '{ print \"*\" }' f",
    "a-regular-expression": "awk '/a?b/ { print $1 * 2 }' f",
    "one-behind-print": "awk '{ print /a?b/ }' f",
    "one-behind-else": "awk '{ if (a) b = 1; else /a?b/ }' f",
    "one-behind-do": "awk '{ do /a?b/; while (a) }' f",
    "one-behind-case": "gawk '{ switch (a) { case /a?b/: b = 1 } }' f",
    "a-comment": "awk '{ print $1 # \" ?\n}' f",
    "an-escape": "awk '{ print $1 \\ ? }' f",
    "an-open-string": "awk '{ print \" ? }' f",
    "its-own-text": "awk 'BEGIN { print PROCINFO[\"argv\"][1] * 2 }'",
    "in-double-quotes": 'awk "{ print ($1 > 5 ? 1 : 0) }" f',
    "a-text-in-a-value": "x=\"see awk 'a ? b'\"; cat $x",
    "a-text-behind-an-operator": "x=\"see | awk 'a ? b'\"; cat $x",
    "an-argument": "ls awk 'a ? b'",
    "another-name": "hawk 'a ? b'",
    "a-reader-beside-it": "awk '{ print $1 }' f; cat *",
    "not-closed": "awk '{ print ($1 > 5 ? 1 : 0) }",
}

_BARS_THAT_CHOOSE = {
    "awk '/a|b/{print}' f": "awk '/a b/{print}' f",
    "awk '/a/{print} /b|c/{print $1}' f": "awk '/a/{print} /b c/{print $1}' f",
    "awk '{print \"}\"}\n/a|b>c/' f": "awk '{print \"}\"}\n/a b c/' f",
    "awk '/[|x]\\.|b/ {print}; /c|d/' f": "awk '/[ x]\\. b/ {print}; /c d/' f",
    "awk '/a/{print \"|\"} /b|c/' f | sh": "awk '/a/{print \"|\"} /b c/' f | sh",
    "'/a/{print} /b|c/'": "'/a/{print} /b c/'",
    "awk '/[^|]a|[^b]/{print}' f": "awk '/[^ ]a [^b]/{print}' f",
    "awk '/a|[^]/{print}' f": "awk '/a [^]/{print}' f",
}
_BARS_THAT_STAY = {
    "a-pipe-of-the-shell": "awk '{print}' f | sh",
    "a-pipe-of-awk": "awk '{print | \"sh\"}' f",
    "a-pipe-in-an-action": "awk '/a/{print | \"sh\"} /b|c/' f",
    "a-redirect-in-an-action": "awk '/a/{print > \"o\"} /b|c/' f",
    "a-slash-in-an-action": "awk '{print $1 / 2} /a|b/{print}' f",
    "an-expression-in-an-action": "awk '{print /;}/ | \"sh\"} /a|b/' f",
    "a-comment-in-an-action": "awk '{print # }\n | \"sh\"} /a|b/' f",
    "a-comment-between-rules": "awk '{print} # x\n/a|b/' f",
    "an-escape-in-an-action": "awk '{print \\\n| \"sh\"} /a|b/' f",
    "an-inner-brace": "awk '{if (a) {print}} /a|b/' f",
    "an-open-string": "awk '{print \"} /a|b/{print}' f",
    "an-open-action": "awk '/a|b/{print' f",
    "an-open-expression": "awk '{print} /a|b' f",
    "behind-the-expression": "awk '/a/ | \"b\" {print} /c|d/' f",
    "a-slash-in-brackets": "awk '/[/]|x/{print}' f",
    "a-slash-that-is-escaped": "awk '/a\\/|x/{print}' f",
    "a-range": "awk '/a/,/b|c/{print}' f",
    "two-conditions": "awk '/a/ && $2 ~ /b|c/{print}' f",
    "a-bracket-that-closes-late": "awk '/a|b[]/]/{print}' f",
    "two-expressions-in-a-row": "awk '/a/ /b|c/{print}' f",
    "a-condition": "awk 'a || b {print} /c|d/' f",
    "in-double-quotes": 'awk "/a|b/{print}" f',
    "in-dollar-quotes": "awk $'/a|b/{print}' f",
    "a-quote-in-double-quotes": 'echo "\'" /a|b/ "\'"',
    "a-quote-that-is-escaped": "echo \\'/a|b/\\'",
}


@pytest.mark.parametrize(("command", "blanked"), _BARS_THAT_CHOOSE.items())
def test_a_bar_in_an_expression_that_chooses_a_rule_is_blanked(command: str, blanked: str) -> None:
    assert without_choosing_bars(command) == blanked


@pytest.mark.parametrize("command", _BARS_THAT_STAY.values(), ids=_BARS_THAT_STAY.keys())
def test_any_other_bar_stays(command: str) -> None:
    assert without_choosing_bars(command) == command


@pytest.mark.parametrize(("command", "count"), _OPERATORS.items())
def test_an_operator_is_found(command: str, count: int) -> None:
    offsets = list(awk_code_offsets(command))
    assert len(offsets) == count
    assert {command[offset] for offset in offsets} <= set("*?[")


@pytest.mark.parametrize("command", _NOT_READ_AS_CODE.values(), ids=_NOT_READ_AS_CODE.keys())
def test_any_other_character_is_left(command: str) -> None:
    assert list(awk_code_offsets(command)) == []


def test_only_the_operator_of_a_program_with_a_pattern_is_found() -> None:
    command = "awk '{ print ($1 > 5 ? \"*\" : 0) }' f"
    assert list(awk_code_offsets(command)) == [command.index("?")]


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "repeated", ["awk ", "awk -F ", "awk -F'", 'awk -v a="', "awk '? ", "; awk", "awk 'a / "]
)
def test_a_long_text_is_read_in_linear_time(repeated: str) -> None:
    started = time.monotonic()
    list(awk_code_offsets(repeated * 10000 + " ? * '"))
    assert time.monotonic() - started < scaled_cpu_seconds(5)


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "repeated", ["/a|b/{print} ", "/a|b/;", "{", "/", "/[a", ";", "' ", '"', "\\", '{"', "/a\\"]
)
def test_a_long_program_is_read_in_linear_time(repeated: str) -> None:
    started = time.monotonic()
    without_choosing_bars(f"awk '{repeated * 5000}| x' f")
    assert time.monotonic() - started < scaled_cpu_seconds(5)


@pytest.mark.perf_sweep
@pytest.mark.parametrize("bracket", ["[abc]", "[^.]"])
def test_brackets_in_an_expression_that_never_ends_are_read_once(bracket: str) -> None:
    # The short row comes first: with two readings of a bracket the long one never returns.
    for count in (24, 5000):
        started = time.monotonic()
        without_choosing_bars(f"awk '/{bracket * count} | x' f")
        assert time.monotonic() - started < scaled_cpu_seconds(1)
