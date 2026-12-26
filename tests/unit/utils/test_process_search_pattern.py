"""Which word of a ``pgrep`` or ``pkill`` command is its pattern (GitHub #1181)."""

import pytest

from claude_code_hooks_daemon.utils.process_search_pattern import process_pattern_index

_PATTERN = '"^bash .*watch"'


@pytest.mark.parametrize(
    "words",
    [
        [_PATTERN],
        ["-f", _PATTERN],
        ["-af", _PATTERN],
        ["-x", _PATTERN],
        ["-c", "-f", _PATTERN],
        ["-u", "root", "-f", _PATTERN],
        ["-uroot", _PATTERN],
        ["-fu", "root", _PATTERN],
        ["-O", "5", _PATTERN],
        ["-r", "S", _PATTERN],
        ["-F", "run.pid", _PATTERN],
        ["-d", '" "', "-f", _PATTERN],
        ["--full", "--list-full", _PATTERN],
        ["--euid", "0", _PATTERN],
        ["--euid=0", _PATTERN],
        ["--pidfile", "run.pid", _PATTERN],
        ["--", _PATTERN],
        [_PATTERN, "-f"],
        ["-f", _PATTERN, ">", "/dev/null"],
        ["-f", _PATTERN, ">/dev/null", "2>&1"],
        ["2>", "/dev/null", "-f", _PATTERN],
        ["-9", "-f", _PATTERN],
        ["-TERM", "-f", _PATTERN],
        ["-SIGKILL", _PATTERN],
        ["--signal", "HUP", _PATTERN],
        ["-q", "3", _PATTERN],
        ["-ef", _PATTERN],
    ],
)
def test_the_pattern_is_found(words: list[str]) -> None:
    assert process_pattern_index(words) == words.index(_PATTERN)


@pytest.mark.parametrize(
    "words",
    [
        [],
        ["-f"],
        ["-F", _PATTERN],
        ["-fF", _PATTERN],
        ["--pidfile", _PATTERN],
        ["-d", _PATTERN],
        ["--delimiter", _PATTERN],
        ["-u", _PATTERN],
        [_PATTERN, "other"],
        ["other", _PATTERN],
        ["-Z", _PATTERN],
        ["--no-such-option", _PATTERN],
        ["--pidf", _PATTERN],
        ['"-f"', _PATTERN],
        ['-"f"', _PATTERN],
        ["$OPTIONS", _PATTERN],
        [">", _PATTERN],
        ["<", _PATTERN],
    ],
)
def test_a_command_that_is_not_read_for_certain_has_none(words: list[str]) -> None:
    assert process_pattern_index(words) is None
