"""A text that comes back as a word of a command, or that a shell runs, is judged as one."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Stands for a protected file that is there.
_NAME = "real/x" + _SUFFIX

READ_BACK = {
    "input": "cat $(< <(echo '*'))",
    "input-name": "cat $(< <(echo NAME))",
    "input-after-a-blank": "cat $( < <(printf '%s\\n' '*'))",
    "input-kept": "x=$(< <(echo '*')); cat $x",
    "input-quoted-name": 'cat "$(< <(echo NAME))"',
    "last-word": "echo '*'; cat $_",
    "last-word-if-it-worked": "echo '*' && cat $_",
    "last-word-quoted-name": 'echo NAME; cat "$_"',
    "last-word-of-two": "echo x '*'; grep -n foo $_",
    "last-word-of-a-colon": ": '*'; cat ${_}",
    "last-word-of-true": "true '*'; head $_",
}

ONLY_TEXT = {
    "a-note": 'x=$(< note.txt); echo "$x"',
    "a-number": "n=$(< <(echo 5)); echo $n",
    "counted": "wc -l <(echo '*')",
    "last-word-printed": "echo '*'; echo $_",
    "last-word-a-folder": "mkdir out; cd $_",
    "last-word-plain": "echo done; cat $_",
    "last-word-in-quotes": "printf '%s\\n' '* one'; echo \"$_\"",
}


@pytest.mark.parametrize("command", READ_BACK.values(), ids=READ_BACK.keys())
def test_a_text_that_is_read_back_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command.replace("NAME", _NAME)) == Decision.DENY


@pytest.mark.parametrize("command", ONLY_TEXT.values(), ids=ONLY_TEXT.keys())
def test_a_text_that_stays_text_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command.replace("NAME", _NAME)) == Decision.ALLOW
