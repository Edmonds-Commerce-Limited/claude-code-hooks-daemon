"""A bare glob that reaches a variable other than by an assignment (GitHub #1130)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Bash expands the glob where the variable stands without quotes.
EXPANDED = {
    "read": "read x <<< '*'; cat $x",
    "read-options": "read -r -p 'a b' x <<< '*'; cat $x",
    "read-behind-ifs": "IFS= read -r x <<< '*'; cat $x",
    "read-second-name": "read a x <<< 'b *'; cat $x",
    "read-array": "read -ra x <<< '*'; cat ${x[0]}",
    "read-without-a-name": "read <<< '*'; cat $REPLY",
    "read-from-a-pipe": "echo '*' | while read x; do cat $x; done",
    "read-from-a-pipe-past-a-filter": "echo '*' | head -n 1 | while read x; do cat $x; done",
    "read-from-a-group": "{ echo '*'; } | while read x; do cat $x; done",
    "read-from-a-loop": "for a in b; do echo '*'; done | while read x; do cat $x; done",
    "read-from-a-function": "f() { echo '*'; }; f | while read x; do cat $x; done",
    "read-from-a-process": "read x < <(echo '*'); cat $x",
    "read-from-a-process-in-a-loop": "while read x; do cat $x; done < <(printf '%s' '*')",
    "read-from-a-heredoc": "read x <<'E'\n*\nE\ncat $x",
    "read-from-a-variable": "a='*'; read x <<< \"$a\"; cat $x",
    "printf-v": "printf -v x '*'; cat $x",
    "printf-v-attached": "printf -vx '*'; cat $x",
    "printf-v-argument": "printf -v x %s '*'; cat $x",
    "mapfile": "mapfile -t x <<< '*'; cat ${x[0]}",
    "readarray-without-a-name": "readarray -t <<< '*'; cat ${MAPFILE[@]}",
    "argument": "f() { cat $1; }; f '*'",
    "argument-any": "f() { cat $@; }; f a '*'",
    "argument-braces": "f() {\n  cat ${1}\n}\nf '*'",
    "argument-kept": "f() { local p=$1; cat $p; }; f '*'",
    "argument-given-on": "g() { cat $1; }; f() { g \"$1\"; }; f '*'",
    "argument-in-a-loop": "f() { for a; do cat $a; done; }; f '*'",
    "argument-in-a-loop-over-all": "f() { for a in \"$@\"; do cat $a; done; }; f '*'",
    "function-keyword": "function f { cat $1; }; f '*'",
    "set": "set -- '*'; cat $1",
    "second-shell-argument": "bash -c 'cat $1' _ '*'",
    "ansi-c-hexadecimal": "x=$'\\x2a'; cat $x",
    "ansi-c-octal": "x=$'\\052'; cat $x",
    "separator": "IFS=,; x='a,*'; cat $x",
    "env": "env x='*' bash -c 'cat $x'",
    "variable-of-a-second-shell": "x='*' bash -c 'cat $x'",
    "exported": "export x='*'; bash -c 'cat $x'",
    "here-string-in-a-substitution": "x='*'; cat $(cat <<<\"$x\")",
}

NOT_EXPANDED = {
    "read-and-quoted": "read x <<< '*'; echo \"$x\"",
    "read-and-compared": "read a b <<< '* x'; [ \"$a\" = '*' ]",
    "read-of-something-else": "echo '*'; read x < notes.md; cat $x",
    "read-of-another-pipe": "echo '*' | head; ls notes.md | while read x; do cat $x; done",
    "printed-beside-a-loop": "echo '*'; while read x; do cat $x; done < notes.md",
    "printf-v-and-quoted": "printf -v x '*'; echo \"$x\"",
    "mapfile-and-quoted": "mapfile -t x <<< '*'; echo \"${x[0]}\"",
    "argument-quoted": "f() { echo \"$1\"; }; f '*'",
    "argument-of-another-function": ("f() { cat $1; }; g() { echo \"$1\"; }; f notes.md; g '*'"),
    "argument-of-another-command": "f() { cat $1; }; f notes.md; echo '*'",
    "set-options": "set -euo pipefail; cat notes.md; echo '*'",
    "unknown-argument": 'f() { cat $1; }; f "$2"',
    "unknown-read": "read x; cat $x",
    "ansi-c-text": "x=$'a\\tb'; cat $x",
    "separator-without-a-glob": "IFS=,; x='a,b'; cat $x",
    "env-quoted": "env x='*' bash -c 'echo \"$x\"'",
}


@pytest.mark.parametrize("command", EXPANDED.values(), ids=EXPANDED.keys())
def test_a_glob_that_bash_expands_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY


@pytest.mark.parametrize("command", NOT_EXPANDED.values(), ids=NOT_EXPANDED.keys())
def test_a_glob_that_stays_text_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW
