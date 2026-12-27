"""A bare glob that reaches a variable other than by an assignment (GitHub #1130)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_harmless_value_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _judge,
)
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
    "here-string-of-a-loop": "while read x; do cat $x; done <<< '*'",
    "here-string-of-a-group": "{ read x; cat $x; } <<< '*'",
    "here-string-of-a-branch": "if read x; then cat $x; fi <<< '*'",
    "heredoc-of-a-loop": "while read x; do cat $x; done <<X\n*\nX",
    "here-string-of-a-descriptor": "exec 3<<< '*'; read x <&3; cat $x",
    "here-string-of-a-function": "f() { read x; cat $x; }; f <<< '*'",
    "pipe-into-a-function": "f() { read x; cat $x; }; echo '*' | f",
    "here-string-before-the-command": "<<< '*' read x; cat $x",
    "redirection-before-the-command": "f() { cat $1; }; >/dev/stdout f '*'",
    "descriptor-before-the-command": "f() { cat $1; }; 2>&1 f '*'",
    "here-string-before-a-filter": "cat $(<<< '*' cat)",
    "backticks-and-no-variable": "cat `echo '*'`",
    "process-given-to-a-filter": "cat $(cat <(echo '*'))",
    "pipe-into-a-second-shell": "echo '*' | bash -c 'read x; cat $x'",
    "name-of-a-second-shell": "bash -c 'cat $0' '*'",
    "argument-of-a-read-program": "bash -s '*' <<< 'cat $1'",
    "argument-of-a-piped-program": "echo 'cat $1' | bash -s '*'",
    "exported-function": "f() { cat $1; }; export -f f; bash -c \"f '*'\"",
    "named-element": "declare -A a=([k]='*'); cat ${a[k]}",
    "quoted-key": "declare -A a=([\"k\"]='*'); cat ${a[k]}",
    "single-quoted-key": "declare -A a=(['k ]']='*'); cat ${a['k ]']}",
    "key-with-a-blank": "declare -A a=([k k]='*'); cat ${a[k k]}",
    "key-in-a-variable": "k=1; a=([$k]='*'); cat ${a[$k]}",
    "key-in-braces": "k=1; a=([\"${k}\"]='*'); cat ${a[1]}",
    "quoted-key-assigned": "declare -A a; a[\"k\"]='*'; cat ${a[k]}",
    "variable-key-assigned": "k=1; a[$k]='*'; cat ${a[$k]}",
    "variable-key-appended": "k=1; a[$k]+='*'; cat ${a[$k]}",
    "variable-key-declared": "k=1; declare a[$k]='*'; cat ${a[$k]}",
    "appended-beside-another-element": "declare -A a; a[j]=q; a[k]+='*'; cat ${a[k]}",
    "appended-past-another-element": "declare -A a; a[k]='*'; a[j]=q; a[k]+=.md; cat ${a[k]}",
    "default-behind-a-quoted-key": 'declare -A a; cat ${a["k"]:-*}',
    "command-in-arithmetic": "x='*'; y=$((1 + $(cat $x)))",
    "backticks-in-arithmetic": "x='*'; y=$((1 + `cat $x`))",
    "beside-arithmetic": "x='*'; y=$((1 + 2)); cat $x; y=$((3))",
    "subshell-in-a-substitution": "x='*'; y=$((cat $x) )",
    "subshell-in-a-subshell": "x='*'; ((cat $x) )",
    "subshells-of-another-shell": "x='*'; ((cat $x))",
    "subshells-in-a-row": "x='*'; ((1; cat $x) | (cat $x))",
    "extended-glob": "shopt -s extglob; x='*'; cat @((1|$x))",
    "wrapper-with-an-option": "command -p read x <<< '*'; cat $x",
    "input-of-a-substitution": "cat $(< <(echo '*'))",
    "input-of-a-substitution-in-a-variable": "x=$(< <(printf '%s' '*')); cat $x",
    "input-of-backticks": "cat `< <(echo '*')`",
    "last-word": "echo '*'; cat $_",
    "last-word-in-braces": "echo '*' && cat ${_}",
    "last-word-behind-an-input": "wc -l < notes.md; echo a '*'; cat $_",
    "last-word-kept": "echo '*'; x=$_; cat $x",
    "last-word-in-a-substitution": "echo '*'; cat $(ls $_)",
    "last-word-beside-a-substitution": "echo '*'; cat $(ls notes.md) $_",
    "last-word-of-a-group": "{ echo '*'; }; cat $_",
}

NOT_EXPANDED = {
    "here-string-of-another-loop": (
        "while read x; do cat $x; done < notes.md; while read y; do echo \"$y\"; done <<< '*'"
    ),
    "here-string-of-another-function": (
        "f() { read x; cat $x; }; g() { read y; echo \"$y\"; }; f < notes.md; g <<< '*'"
    ),
    "arithmetic": "x='*'; [[ $x == y ]]; y=$((10#$x + (1 + $((2 + $x)))))",
    "arithmetic-command": "x='*'; (( 10#$x == 1 )) && ls",
    "target-of-a-redirection": "f() { cat $1; }; f notes.md > out.txt; echo '*'",
    "name-of-the-script": "echo '*'; cat $0",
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
    "input-of-a-substitution-quoted": "echo \"$(< <(echo '*'))\"",
    "input-of-a-substitution-from-a-file": "echo '*'; cat $(< notes.md)",
    "last-word-quoted": "echo '*'; echo \"$_\"",
    "last-word-of-another-command": "echo '*'; mkdir -p out && cd $_",
    "last-word-is-no-glob": "echo '*' notes.md; cat $_",
    "last-word-of-a-subshell": "ls notes.md; (echo '*'); cat $_",
}


@pytest.mark.parametrize("command", EXPANDED.values(), ids=EXPANDED.keys())
def test_a_glob_that_bash_expands_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY


_REPOSITORY = Path(__file__).parents[4]
_LONG_SCRIPTS = [
    ".claude/init.sh",
    ".claude/provision.sh",
    "install.sh",
    "scripts/lib/python_discovery.sh",
    "scripts/upgrade.sh",
]


@pytest.mark.parametrize("script", _LONG_SCRIPTS)
def test_a_long_script_of_this_repository_can_be_written(project: Path, script: str) -> None:
    content = (_REPOSITORY / script).read_text()
    written = {"file_path": str(project / "scripts" / Path(script).name), "content": content}
    assert _judge(project, "Write", written) == Decision.ALLOW


def test_a_text_of_very_many_values_is_no_worse_off_for_the_routes(project: Path) -> None:
    """Past the bound the routes are left out: a value that is never expanded stays text."""
    joined = "".join(f"$x{n}" for n in range(30))
    many = "".join(f"x{n}=$(f a); x{n}=$(g b); x{n}=c{n}\n" for n in range(30))
    command = (
        "f() { for a in $1 $2; do echo $a; done; }\ng() { f $1; f $2; }\n"
        f'any=\'*\'\n[ "$any" = "$1" ]\n{many}' + f"y={joined}; echo $y $y $y\n" * 40
    )
    assert _bash(project, command) == Decision.ALLOW


@pytest.mark.parametrize("command", NOT_EXPANDED.values(), ids=NOT_EXPANDED.keys())
def test_a_glob_that_stays_text_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW
