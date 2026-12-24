"""Script text the outer shell expands before a shell or eval runs it is a doubt.

A -c body, or eval text, that holds a variable the outer shell expands hands
the inner shell text the guard cannot see, so the command warns, and what the
text shows is judged all the same. A substitution of literal text is judged
(see ``test_secret_file_guard_substituted_scripts``). An eval of plain text that
moves the shell is followed.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _FROM_C,
    _judge,
    _warning,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

_READ = "grep -" + "R foo x"
_VAR = chr(36) + "v"
_SUB = chr(36) + chr(40)
_TICK = chr(96)
_ANSI = chr(36) + chr(39)
_DQ = chr(34)

#: Such text that shows the read all the same, or a read after it.
SHOWN_READS = [
    f"sh -c {_DQ}{_SUB}echo {_READ}){_DQ}",
    f"eval {_DQ}{_SUB}echo {_READ}){_DQ}",
    f"bash -c {_DQ}echo \\{chr(36)}HOME; {_READ}{_DQ}",
    f"eval {_DQ}{_ANSI}{_CD} ..'{_DQ} && {_READ}",
]

#: A -c body or eval text the outer shell expands first: not known.
EXPANDED_SCRIPT_TEXT = [
    f"v='{_READ}'; bash -c {_DQ}{_VAR}{_DQ}",
    f"v='{_READ}'; eval {_DQ}{_VAR}{_DQ}",
    f"bash -c {_DQ}{_VAR}{_DQ}",
    f"sh -c {_VAR}",
    f"bash -c {_DQ}ls; {_VAR}{_DQ}",
    f"eval {_DQ}{_VAR}{_DQ}",
    f"eval {_VAR}",
    f"eval {_TICK}echo {_READ}{_TICK}",
    f"eval {_DQ}{_ANSI}{_READ}'{_DQ}",
]

#: An eval of plain text that moves the shell.
EVAL_MOVES = [
    f"{_FROM_C}eval {_ANSI}{_CD} ..' && {_READ}",
    f"{_FROM_C}eval '{_CD} ..' && {_READ}",
    f"{_FROM_C}eval {_CD} .. && {_READ}",
]

#: -c bodies and eval text with a literal `$`, or an expanded argument after the body.
EXPANDED_SCRIPT_EVERYDAY = [
    f"bash -c 'echo {chr(36)}HOME'",
    f"bash -c 'make test' {_DQ}{_VAR}{_DQ}",
    f"bash -c {_DQ}make test{_DQ}",
    "eval 'make test'",
    f"eval {_ANSI}make test'",
    "eval 'ls' && grep -" + "R foo src",
]


@pytest.mark.parametrize("command", EXPANDED_SCRIPT_TEXT)
def test_script_text_the_outer_shell_expands_warns(project: Path, command: str) -> None:
    _warning(command, project)


@pytest.mark.parametrize("command", SHOWN_READS + EVAL_MOVES)
def test_a_read_the_command_shows_is_denied(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", EXPANDED_SCRIPT_EVERYDAY)
def test_literal_script_text_reading_nothing_protected_is_allowed(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
