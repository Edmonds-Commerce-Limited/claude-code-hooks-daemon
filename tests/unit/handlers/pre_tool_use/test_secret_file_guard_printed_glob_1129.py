"""A quoted glob that echo prints is judged where another command gets the text (GitHub #1129)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_LOOP = "while read x; do cat $x; done"

READ_AGAIN = {
    "piped": f"echo '*.sec*' | {_LOOP}",
    "group": f"{{ echo '*.sec*'; }} | {_LOOP}",
    "group-printf": f"{{ printf '%s' '*.sec*'; }} | {_LOOP}",
    "subshell": f"( echo '*.sec*' ) | {_LOOP}",
    "loop": f"for a in b; do echo '*.sec*'; done | {_LOOP}",
    "branch": f"if true; then echo '*.sec*'; fi | {_LOOP}",
    "last-argument": "echo '*.sec*'; cat $_",
    "last-argument-braces": "echo '*.sec*'; cat ${_}",
    "last-argument-of-grep": "grep '*.sec*'; cat $_",
    "process-substitution": "cat $(grep . <(echo '*.sec*'))",
    "function": "f() {\n  echo '*.sec*'\n}\ncat $(f)",
    "function-piped": f"f() {{\n  echo '*.sec*'\n}}\nf | {_LOOP}",
    "second-shell-piped": f"bash -c 'echo \"*.sec*\"' | {_LOOP}",
    "second-shell-in-a-group": f"{{ bash -c 'echo \"*.sec*\"'; }} | {_LOOP}",
    "second-shell-in-a-substitution": "cat $(bash -c 'echo \"*.sec*\"')",
}

ONLY_SHOWN = {
    "plain": "echo '*.sec*'",
    "printf": "printf '*.sec*\\n'",
    "filter": "echo '*.sec*' | grep a",
    "group": "{ echo '*.sec*'; echo a; }",
    "group-into-a-filter": "{ echo '*.sec*'; } | head -n 1",
    "branch": "if true; then echo '*** a'; fi",
    "loop-beside-a-piped-one": f"for a in b; do echo '*.sec*'; done; ls | {_LOOP}",
    "function": "f() {\n  echo '*.sec*'\n}\nf",
    "function-beside-a-substitution": "f() {\n  echo '*.sec*'\n}\nx=$(date)\nf",
    "second-shell": "bash -c 'echo \"*.sec*\"'",
    "grep": "grep '*.sec*' notes.md",
    "grep-in-a-substitution": "x=$(grep '*.sec*' notes.md)",
    "grep-in-a-piped-group": "{ grep 'a*' notes.md; } | sort",
    "last-argument-in-single-quotes": "echo '*.sec*'; perl -ne 'print $_' notes.md",
}


@pytest.mark.parametrize("command", READ_AGAIN.values(), ids=READ_AGAIN.keys())
def test_text_that_comes_back_as_a_word_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("command", ONLY_SHOWN.values(), ids=ONLY_SHOWN.keys())
def test_text_that_is_only_shown_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW
