"""Two of the guard's text scans run in linear time and keep their exact results.

The computed-directory-change pattern and the quoted-string reader are checked on a
fixed table whose expected values were recorded from the earlier implementation, and
on long inputs that must finish inside a small, load-scaled bound. Only the
quoted-string bound separates the old and new forms (the old reader backtracked
exponentially); the directory-change bound guards against a future regression.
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
        ("cd $R", ("cd $R", "cd", None, None)),
        ("cd -P $R", ("cd -P $R", "cd", None, None)),
        ("cd -a -b$X ", ("cd -a -b$X", "cd", None, None)),
        ('pushd "$D"', ('pushd "$D"', "pushd", None, None)),
        ("tar -C $R -xf a", ("-C $R", None, "-C", None)),
        ("git --directory=$R status", ("--directory=$R", None, None, "--directory")),
        ("cd /tmp", None),
        ("cd -- `pwd`", ("cd -- `pwd`", "cd", None, None)),
        ("echo cd$R", None),
        ("cd -L -P /fixed", None),
    ],
)
def test_the_computed_directory_change_pattern_keeps_its_matches(
    text: str, expected: tuple[str, str | None, str | None, str | None] | None
) -> None:
    found = guard._COMPUTED_CHDIR_RE.search(text)
    got = None if found is None else (found.group(0), *found.group("kw", "opt", "long"))
    assert got == expected


@pytest.mark.perf_sweep
@pytest.mark.parametrize("separator", ["\t", " ", chr(0x1C), chr(0xA0)])
def test_the_computed_directory_change_pattern_is_linear(separator: str) -> None:
    text = "cd" + separator + ("-!" + separator) * _LONG + "/fixed"
    assert _elapsed(lambda: guard._COMPUTED_CHDIR_RE.search(text)) < scaled_cpu_seconds(
        _BOUND_SECONDS
    )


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
