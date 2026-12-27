"""A double-quoted string that holds a substitution is one piece of its statement (#1125)."""

import time

import pytest

from claude_code_hooks_daemon.utils.recursive_search import command_segments
from tests.load_scaling import scaled_cpu_seconds

_REPEATS = 1000
_CPU_SECONDS = 2.0

COUNT = 'echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"'

KEPT_WHOLE = {
    "bar-in-nested-quotes": COUNT,
    "semicolon-in-nested-quotes": 'echo "n: $(grep -c "a;b" f)"',
    "line-end-in-nested-quotes": 'echo "n: $(grep -c "a\nb" f)"',
    "two-deep": 'echo "n: $(echo "$(grep -c "a|b" f)")"',
}


@pytest.mark.parametrize("text", KEPT_WHOLE.values(), ids=KEPT_WHOLE.keys())
def test_a_separator_in_nested_quotes_does_not_split(text: str) -> None:
    assert command_segments(text, nested_quotes=True) == [(text, False)]


@pytest.mark.parametrize("text", KEPT_WHOLE.values(), ids=KEPT_WHOLE.keys())
def test_the_statements_around_it_are_still_apart(text: str) -> None:
    found = command_segments(f"cat a; {text} | cat; cat b", nested_quotes=True)
    assert found == [("cat a", False), (text, False), ("cat", True), ("cat b", False)]


@pytest.mark.parametrize("separator", ["; ", " && ", " || ", "\n"])
@pytest.mark.parametrize("text", KEPT_WHOLE.values(), ids=KEPT_WHOLE.keys())
def test_a_command_outside_the_quotes_is_never_hidden(text: str, separator: str) -> None:
    command = separator.join(("cat x | cat y", text, "cat z | cat w"))

    def outside(nested_quotes: bool) -> list[tuple[str, bool]]:
        found = command_segments(command, nested_quotes=nested_quotes)
        return [(piece, piped) for piece, piped in found if piece.startswith("cat ")]

    assert outside(True) == outside(False)
    assert outside(True) == [("cat x", False), ("cat y", True), ("cat z", False), ("cat w", True)]


def test_an_unclosed_substitution_is_read_as_before() -> None:
    text = 'echo "n: $(grep "a|b" f; cat c'
    assert command_segments(text, nested_quotes=True) == command_segments(text)


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "text",
    [
        'echo "n: $(grep -c "a|b" <<< "$out")"; ' * _REPEATS,
        '"$(a "b" (' * _REPEATS,
        '"$(a" (' * _REPEATS,
        '"$( \' " "$( \' " (' * _REPEATS,
    ],
    ids=["closed", "never-closed", "never-closed-short", "beside-apostrophes"],
)
def test_a_long_text_is_split_in_time(text: str) -> None:
    before = time.process_time()
    command_segments(text, nested_quotes=True)
    assert time.process_time() - before < scaled_cpu_seconds(_CPU_SECONDS)


def test_without_the_option_nothing_changes() -> None:
    assert len(command_segments(COUNT)) > 1
