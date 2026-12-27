"""The leading-assignment pattern keeps its exact matches and stays fast on long input.

Expected values were recorded from the earlier implementation. The long-input test
is a bound, not a regression detector: the earlier form was also fast on CPython,
and the possessive form exists so no engine has an ambiguous path to backtrack.
"""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils import secret_file_matching as matching
from claude_code_hooks_daemon.utils import shell_segmentation
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope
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


@pytest.mark.perf_sweep
@pytest.mark.parametrize("repeated", ["$00", "${a}0", "a$0", "$0/"])
def test_a_quoted_name_before_a_glob_is_read_in_one_way(repeated: str) -> None:
    # The short text comes first: two ways to read each part double the time with every repeat.
    for count in (24, _LONG):
        text = f'cat "{repeated * count}"'
        started = time.perf_counter()
        assert matching._begun_names_unquoted(text) == text
        assert time.perf_counter() - started < scaled_cpu_seconds(_BOUND_SECONDS)


@pytest.mark.perf_sweep
@pytest.mark.parametrize("separator", [chr(0), chr(0x1C), chr(0xA0), " "])
def test_the_leading_assignment_pattern_is_linear(separator: str) -> None:
    text = (separator + "A=") * _LONG
    started = time.perf_counter()
    matching._PLAIN_LEADING_ASSIGNMENTS.match(text)
    assert time.perf_counter() - started < scaled_cpu_seconds(_BOUND_SECONDS)


@pytest.mark.parametrize(
    "command",
    [
        'a b; c \'d;e\' && f "g\\"h;" | i',
        "a\\;b;c 'open; d",
        "x;;y\\",
        "",
    ],
)
def test_the_state_of_each_place_is_that_of_the_text_before_it(command: str) -> None:
    for end in range(len(command) + 1):
        assert matching._shell_state_at(command, end) == matching._shell_state_at(
            command[:end], end
        )


def _characters_read(monkeypatch: pytest.MonkeyPatch, command: str) -> int:
    read = 0
    starts_comment = shell_segmentation._starts_comment

    def counted(text: str, index: int) -> bool:
        nonlocal read
        read += 1
        return starts_comment(text, index)

    with monkeypatch.context() as patched, request_memo_scope():
        patched.setattr(shell_segmentation, "_starts_comment", counted)
        assert not list(matching.iter_protected_mentions(command, ("**/*.hush.kk",)))
    return read


@pytest.mark.parametrize("shape", ["echo x{}.hush.kk", "grep x{}.hush.kk f"])
def test_the_work_grows_with_the_command_not_with_its_square(
    monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    commands = ["; ".join(shape.format(i) for i in range(count)) for count in (40, 160)]
    few, many = (_characters_read(monkeypatch, command) for command in commands)
    assert many < few * 6


@pytest.mark.parametrize("host", ["jq", "'jq'", 'j"q"', "j\\q"])
def test_a_jq_program_is_known_however_its_name_is_quoted(host: str) -> None:
    command = f"{host} .a.hush.kk f"
    start = command.index(".a.hush")
    assert matching._occurrence_is_jq_program(command, start, start + len(".a.hush.kk")) is True
