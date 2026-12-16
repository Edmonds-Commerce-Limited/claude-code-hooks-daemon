"""The guard's quoted-string reader runs in linear time and keeps its exact results.

The reader is checked on a fixed table of expected values and on long inputs that
must finish inside a small, load-scaled bound.
"""

from __future__ import annotations

import time

import pytest
from tests.load_scaling import scaled_cpu_seconds

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard

_B = "\\"
#: Repetitions in a long input: far past where a backtracking scan would stall.
_LONG = 4_000
#: The idle-host bound for one scan of a long input.
_BOUND_SECONDS = 0.5


def _elapsed(action: object) -> float:
    started = time.perf_counter()
    assert callable(action)
    action()
    return time.perf_counter() - started


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("'a' \"b\"", ["a", "b"]),
        (f'"a{_B}"b"', [f'a{_B}"b']),
        (f"'a{_B}'", [f"a{_B}"]),
        (f"\na'{_B}{_B}''", [f"{_B}{_B}"]),
        ('"unterminated', []),
        (f"'x{_B}'y'z'", [f"x{_B}'y"]),
        (f'"{_B}{_B}" and \'{_B}"\'', [f"{_B}{_B}", f'{_B}"']),
        ("", []),
    ],
)
def test_the_quoted_string_reader_keeps_its_results(text: str, expected: list[str]) -> None:
    assert list(guard._quoted_string_bodies(text)) == expected


@pytest.mark.perf_sweep
@pytest.mark.parametrize("unit", [_B + "a", _B + _B + "a", _B])
def test_the_quoted_string_reader_is_linear_on_an_unclosed_quote(unit: str) -> None:
    text = '"' + unit * _LONG
    assert _elapsed(lambda: list(guard._quoted_string_bodies(text))) < scaled_cpu_seconds(
        _BOUND_SECONDS
    )
