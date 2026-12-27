"""Which characters of an ``awk`` program are operators and no file pattern."""

import time

import pytest

from claude_code_hooks_daemon.utils.awk_code import awk_code_offsets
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
