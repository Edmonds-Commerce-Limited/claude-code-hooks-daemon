"""The pattern of ``pgrep`` and ``pkill`` is matched against processes, not files (GitHub #1181).

Where another program gets the same words, or the shell expands them, they are still refused.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

SEARCHED = {
    "full": 'pgrep -f "^bash .*watch"',
    "list-full": 'pgrep -af "^bash .*watch"',
    "single-quotes": "pgrep -af '^bash .*watch'",
    "bracket": "pgrep -af '[b]ash .*watch'",
    "star-word": "pgrep -af 'run *'",
    "exact": 'pgrep -x "ba.*"',
    "count": 'pgrep -c -f "a .*watch"',
    "no-option": "pgrep '.*sh'",
    "user": "pgrep -u root -f 'a .*watch'",
    "pkill": "pkill -f 'a .*watch'",
    "pkill-signal": "pkill -TERM -f 'a .*watch'",
    "behind-another-command": "cd sub && pgrep -af 'a .*watch'",
    "in-front-of-another-command": "pgrep -af 'a .*watch'; echo done",
    "silenced": "pgrep -f 'a .*watch' >/dev/null 2>&1 || echo none",
    "piped-to-a-filter": "pgrep -af 'a .*watch' | grep -c x",
    "in-a-condition": "if pgrep -f 'a .*watch' >/dev/null; then echo y; fi",
    "in-a-substitution": 'n=$(pgrep -c -f "a .*watch"); echo "$n"',
    "behind-a-wrapper": "timeout 5 pgrep -f 'a .*watch'",
    "in-a-shell-body": "bash -c 'pgrep -f \"a .*watch\"'",
}

REACHED = {
    "unquoted": "pgrep -f *",
    "pid-file-by-name": f"pgrep -F real/x{_SUFFIX}",
    "pid-file-by-long-name": f"pkill --pidfile=real/x{_SUFFIX}",
    "pid-file-beside-a-pattern": f"pgrep -F real/x{_SUFFIX} -f 'a .*watch'",
    "delimiter-is-printed": "cat $(pgrep -d ' .*watch' -f a)",
    "reader-beside-it": "pgrep -f 'a .*watch'; cat *",
    "reader-with-the-same-words": "cat a .*watch",
    "substitution-in-the-pattern": 'pgrep -f "$(cat *)"',
    "last-argument-again": "pgrep -f 'a .*watch'; cat $_",
    "shell-body": "bash -c 'cat *'",
}


@pytest.mark.parametrize("command", SEARCHED.values(), ids=SEARCHED.keys())
def test_a_process_pattern_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW


@pytest.mark.parametrize("command", REACHED.values(), ids=REACHED.keys())
def test_a_word_that_reaches_a_file_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY
