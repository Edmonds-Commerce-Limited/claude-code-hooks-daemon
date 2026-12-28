"""Which lines of a script set a name that they do not write out (GitHub #1227)."""

from time import process_time

import pytest

from claude_code_hooks_daemon.utils.computed_names import sets_a_computed_name
from tests.load_scaling import scaled_cpu_seconds

_LONG_LINE = 20_000
_LONG_LINE_SECONDS = 2.0


@pytest.mark.parametrize(
    "line",
    [
        *('declare "$1"', "typeset $1", 'local "$1=a"', 'export "$1"', 'readonly "$1"'),
        *('unset "$1"', "unset n $1", 'let "$1 = 1"', "let n=1,$1=2", "declare n$1=a"),
        *("declare $(a)", "declare `a`", 'local n=$(a "$b") "$1"', 'local n="$2" "$1"'),
        *('read -r "$1"', 'read -rp "$2" "$1"', 'read -a "$1"', 'read -ra"$1"', 'read "$2" n'),
        *('IFS= read -r "$1"', "read -r n $1 < b", 'read -r -- "$1"', "read -t 1 n $1"),
        *('mapfile -t "$1"', 'readarray -n 1 "$1"', "getopts ab $1", 'printf -v "$1" a'),
        *('printf -v"$1" a', 'if read -r "$1"; then', 'a && declare "$1"', 'f() { read "$1"; }'),
        *('a) unset "$1" ;;', 'command read "$1"', '\\read "$1"', 'while ! read "$1"; do'),
        *('(read "$1")', 'n=$(a; declare "$1")', 'k=1 export "$1"'),
    ],
)
def test_a_name_that_is_not_written_out_is_known(line: str) -> None:
    assert sets_a_computed_name(line)


@pytest.mark.parametrize(
    "line",
    [
        *('local n="$1"', "local n=$1 m=$2", 'export N="$1:$N"', "declare -A n=([$1]=a)"),
        *('readonly n="$(cd "$(dirname "$0")/.." && pwd)"', 'local n="$(a "$(b "$c")" "$d")"'),
        *("local n=$(a $1)$2", "local n=$((m + $1))", "unset n", 'unset "n[$1]"', "let n=$1"),
        *('read -r n <<< "$1"', "read -r n < $1", 'read -rp "$1" n', 'read -d "$1" -r n'),
        *("while IFS=$1 read -r n; do", "IFS=$'\\n' read -r n m", 'mapfile -t n < "$1"'),
        *('mapfile -t n < <(a "$1")', 'readarray -d "$1" n', 'getopts "$1" n', "getopts ab n $1"),
        *('printf "%s" "$1"', 'printf -v n "%s" "$1"', 'printf -- "$1"', 'echo read "$1"'),
        *("echo 'read $1'", 'a "declare $1"', "read -r n; a $1", "read -r n && a $1", "n=$1"),
        *("a --read $1", "./read $1", "unset n >&$1", "local n # $1", "let n+=1"),
    ],
)
def test_a_line_that_writes_its_names_out_is_not(line: str) -> None:
    assert not sets_a_computed_name(line)


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "part", ['"', "'", "read ", 'read "', "read \\", "local n=$(", "a) ", "n$"]
)
def test_a_long_line_is_read_in_time(part: str) -> None:
    begun = process_time()
    sets_a_computed_name(f"read {part * _LONG_LINE}")
    assert process_time() - begun < scaled_cpu_seconds(_LONG_LINE_SECONDS)
