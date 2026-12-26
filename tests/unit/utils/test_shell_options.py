"""Where a shell's options hand it a command string (GitHub #1090).

Each row was checked against bash: options go on until the first word that is none, `-o` and
`-O` take a word each, and the code is the first word after ALL options.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.command_position import command_position_view
from claude_code_hooks_daemon.utils.git_commit_parsing import git_invocations
from claude_code_hooks_daemon.utils.shell_options import (
    shell_code_position,
    shell_runs_its_input,
)

_CODE = "git switch -c x"

_WITH_CODE = [
    ["-c", _CODE],
    ["-ec", _CODE],
    ["-lc", _CODE, "name", "argument"],
    ["-c", "-x", _CODE],
    ["-e", "-u", "-c", _CODE],
    ["-euo", "pipefail", "-c", _CODE],
    ["-euoc", "pipefail", _CODE],
    ["-o", "pipefail", "-c", _CODE],
    ["+eo", "pipefail", "-c", _CODE],
    ["-oO", "pipefail", "extglob", "-c", _CODE],
    ["-c", "--", _CODE],
    # A plus sign asks for the command string as well.
    ["+c", _CODE],
    ["+ec", _CODE],
    ["--norc", "-c", _CODE],
    ["--rcfile", "file", "-c", _CODE],
]

_WITHOUT_CODE = [
    [],
    ["-c"],
    ["-euo", "pipefail"],
    ["script.sh", "-c", _CODE],
    ["-", "-c", _CODE],
    ["--", "-c", _CODE],
    ["-euo", "pipefail", "script.sh", "-c", _CODE],
    ["--norc", "script.sh"],
]


@pytest.mark.parametrize("words", _WITH_CODE, ids=" ".join)
def test_the_code_is_the_first_word_after_all_options(words: list[str]) -> None:
    assert shell_code_position(words) == words.index(_CODE)


@pytest.mark.parametrize("words", _WITHOUT_CODE, ids=" ".join)
def test_a_shell_without_a_command_string_has_no_code(words: list[str]) -> None:
    assert shell_code_position(words) is None


def test_a_word_only_the_shell_can_resolve_ends_the_reading() -> None:
    assert shell_code_position(["-e", None, "-c", _CODE]) is None


def test_code_only_the_shell_can_resolve_keeps_its_place() -> None:
    assert shell_code_position(["-euo", "pipefail", "-c", None]) == 3


@pytest.mark.parametrize(
    "options", ["-c", "-euo pipefail -c", "-c -x", "-euoc pipefail", "+eo pipefail -c"]
)
def test_the_readers_built_on_it_see_the_body(options: str) -> None:
    command = f"bash {options} '{_CODE}'"
    assert [run.subcommand for run in git_invocations(command)] == ["switch"]
    assert f"'{_CODE}'" not in command_position_view(command)


@pytest.mark.parametrize(
    ("words", "runs_input"),
    [
        ([], True),
        (["-"], True),
        (["-x", "-euo", "pipefail"], True),
        (["--rcfile", "x"], True),
        (["-s", "--", "one"], True),
        (["-es", "one"], True),
        (["/dev/stdin"], True),
        (["s.sh"], False),
        (["-", "s.sh"], False),
        (["-o", "pipefail", "s.sh"], False),
        (["-c", "cat"], False),
        ([None], False),
    ],
)
def test_when_a_shell_runs_what_it_reads(words: list[str | None], runs_input: bool) -> None:
    assert shell_runs_its_input(words) is runs_input
