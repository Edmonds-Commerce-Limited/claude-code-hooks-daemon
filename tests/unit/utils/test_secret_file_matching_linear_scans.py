"""The leading-assignment pattern runs in linear time and keeps its exact matches.

Expected values were recorded from the earlier implementation; long inputs must
finish inside a small, load-scaled bound.
"""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils import secret_file_matching as matching
from tests.load_scaling import scaled_cpu_seconds

#: Repetitions in a long input: far past where a backtracking scan would stall.
_LONG = 4_000
#: The idle-host bound for one scan of a long input.
_BOUND_SECONDS = 0.5


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A=1 B=2 cmd", "A=1 B=2 "),
        ("A=$x cmd", None),
        ("  _X=a\tcmd", "  _X=a\t"),
        ("cmd", None),
        ("A= B= ", "A= B= "),
        ("1A=2 x", None),
        ("A=b\nB=c d", "A=b\nB=c "),
    ],
)
def test_the_leading_assignment_pattern_keeps_its_matches(text: str, expected: str | None) -> None:
    found = matching._PLAIN_LEADING_ASSIGNMENTS.match(text)
    assert (None if found is None else found.group(0)) == expected


@pytest.mark.parametrize("separator", [chr(0), chr(0x1C), chr(0xA0), " "])
def test_the_leading_assignment_pattern_is_linear(separator: str) -> None:
    text = (separator + "A=") * _LONG
    started = time.perf_counter()
    matching._PLAIN_LEADING_ASSIGNMENTS.match(text)
    assert time.perf_counter() - started < scaled_cpu_seconds(_BOUND_SECONDS)
