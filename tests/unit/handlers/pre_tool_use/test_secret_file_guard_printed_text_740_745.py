"""Quoted text that is printed, shown or posted names no file (GitHub #740, #745).

``cat`` without an operand passes its input on, and a teamchat message verb posts it. A star or
a pattern in quoted text that goes only there is prose. A program that may run the text, or read
names from it, keeps it judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_PATTERN = 'echo ".*regenerable-data"'
_STAR = 'echo "More * text"'


@pytest.mark.parametrize(
    "command",
    [
        f"{_PATTERN} | cat",
        f"{_PATTERN} | cat -n",
        f"{_PATTERN} | cat | sort | cat -A",
        f"{_STAR} > n.md && cat n.md",
        f"{_STAR} > n.md && teamchat reply x < n.md",
        f"{_STAR} >> n.md; teamchat say --to s --team t < 'n.md'",
        "printf '%s\\n' \"More * text\" > out/n.md && teamchat reply 'x' < out/n.md",
    ],
)
def test_text_that_is_only_shown_or_posted_is_no_file_name(project: Path, command: str) -> None:
    assert _bash(project, command) is Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "cat *",
        f"{_PATTERN} | cat *",
        f"{_PATTERN} | cat - *",
        'echo "cat *" | cat | bash',
        'echo "*" | cat | xargs cat',
        'echo "cat *" | cat > run.sh',
        'x=$(echo "*" | cat); cat $x',
        f"{_STAR} > n.md && cat *",
        'echo "cat *" > n.md && bash n.md',
        'echo "cat *" > n.md && bash < n.md',
        'echo "*" > n.md && xargs cat < n.md',
        'echo "cat *" > n.md && cat n.md | bash',
        'echo "cat *" > n.md && teamchat run bash < n.md',
        'echo "cat *" > n.md && ./teamchat reply x < n.md',
        'echo "cat *" > run.sh && teamchat reply x < run.sh',
    ],
)
def test_text_that_may_be_run_or_name_files_stays_judged(project: Path, command: str) -> None:
    assert _bash(project, command) is Decision.DENY
