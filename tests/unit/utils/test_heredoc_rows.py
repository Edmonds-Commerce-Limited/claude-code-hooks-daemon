"""Which rows of a quoted here-document a ``while read`` loop keeps as text (GitHub #1211)."""

import time

import pytest

from claude_code_hooks_daemon.utils.heredoc_rows import row_globs_blanked, rows_put_to_use
from tests.load_scaling import scaled_cpu_seconds

_ROWS = "first\tlocal x=1\nsecond\t  *) fail 'a?b' ;;\n"
_BLANK_ROWS = "first\tlocal x=1\nsecond\t  _) fail '___' ;;\n"


def _loop(body: str, *, header: str = "while IFS=$'\\t' read -r name piece; do") -> str:
    return f"{header}\n  {body}\ndone <<'ROWS'\n{_ROWS}ROWS\n"


def _is_kept_as_text(script: str) -> bool:
    blanked = row_globs_blanked(script)
    assert blanked in (script, script.replace(_ROWS, _BLANK_ROWS))
    return blanked != script


@pytest.mark.parametrize(
    "body",
    [
        'run_it "$name" "$piece"',
        'printf "%s\\n" "$piece"',
        'out="${source//"$piece"/"$name"}"; printf "%s" "$out" > "$copy"',
        "out=${source/$piece/$name}",
        'local kept=$piece; use "$kept"',
        'if [[ $line == "$piece" ]]; then hits=$((hits + 1)); fi',
        'case $piece in a) echo "$name" ;; esac',
        "echo ${#piece}",
        'bash "$runner" "$piece"',
        'LIBRARY="$tmp/$name" bash "$0" "$piece"',
        'LIBRARY="$tmp/$name" bash "$0"',
        "cat > note <<EOF\n$piece\nEOF",
        'piece=${piece//<NL>/$nl}; use "$piece"',
        'out=$(run_it "$piece"); echo "$out"',
        'for one in "$name" "$piece"; do echo "$one"; done',
        'cat "$piece"',
        'git commit -m "$piece"',
        'out="$(echo "$(echo "$piece")")"; echo "$out"',
        'use "$(printf %s "$piece")"',
        'for key in "${!seen[@]}"; do use "$key" "$piece"; done',
        'echo "$piece" | sort',
        "note='$piece'; use \"$note\"",
        "# eval $piece",
        'echo "$piece" > "$tmp/$name.sh"; LIBRARY="$tmp/$name.sh" bash "$0"',
        'echo "$piece" > "$tmp/a.sh"; source "$tmp/b.sh"',
        'echo one > "$tmp/$name.sh"; bash "$tmp/$name.sh"',
    ],
)
def test_a_value_the_shell_never_expands_is_text(body: str) -> None:
    assert _is_kept_as_text(_loop(body))


@pytest.mark.parametrize(
    "body",
    [
        "cat $piece",
        "$piece",
        'eval "$piece"',
        'bash -c "$piece"',
        'sh -ec "$piece"',
        'ssh host "$piece"',
        'echo "$piece" | bash',
        'echo "$piece" | xargs cat',
        "kept=$piece; cat $kept",
        'kept="$piece"; eval "$kept"',
        'kept=("$piece"); cat ${kept[0]}',
        'for one in "$piece"; do cat $one; done',
        "for one in $piece; do echo; done",
        'printf -v kept "%s" "$piece"; cat $kept',
        'set -- "$piece"; cat $1',
        'out="$(cat $piece)"',
        "out=`cat $piece`",
        "ref=piece; cat ${!ref}",
        'cat $(echo "$piece")',
        'cat $(printf %s "$piece")',
        'cat `echo "$piece"`',
        'for f in $(echo "$piece"); do cat "$f"; done',
        'x=$(cat $(echo "$piece"))',
        'x=$(echo "$piece"); cat $x',
        'while read -r x; do cat $x; done < <(echo "$piece")',
        "declare -n ref=piece; cat $ref",
        "export piece; bash -c 'cat $piece'",
        "export piece; run='cat $piece'; eval \"$run\"",
        "export piece; bash <<'EOF'\ncat $piece\nEOF",
        'bash <<< "$piece"',
        'echo "$piece" | while read -r x; do cat $x; done',
        'echo "$piece" |\n  bash',
        'echo "$piece" |& bash',
        '{ echo "$piece"; } | bash',
        'find . -name "$piece" -exec cat {} +',
        'git grep x -- "$piece"',
        'grep -r x --include="$piece" .',
        "bash",
        "xargs cat",
        "cat <<EOF | bash\n$piece\nEOF",
        "bash <<EOF\n$piece\nEOF",
        'echo "$piece" > "$tmp/$name.sh"; source "$tmp/$name.sh"',
        'printf "%s" "$piece" >>$tmp/a.sh\n  bash -e "$tmp/a.sh"',
        'out=${a/x/"$piece"}; echo "$out" >b.sh; . b.sh',
    ],
)
def test_a_value_the_shell_or_a_program_expands_is_judged(body: str) -> None:
    assert not _is_kept_as_text(_loop(body))


_COPY = 'echo "$piece" > "$tmp/$name.sh"; '


@pytest.mark.parametrize(
    "check",
    [
        'bash -n "$tmp/$name.sh"',
        'bash -n "$tmp/$name.sh" || fail "$name"',
        'if ! bash -nv "$tmp/$name.sh"; then fail "$name"; fi',
        'sh -e -vn -u -- "$tmp/$name.sh"',
        '/bin/bash -n "$tmp/$name.sh"',
        'bash -n "$tmp/$name.sh"; bash "$0" "$tmp/$name.sh"',
    ],
)
def test_a_shell_that_only_checks_a_file_does_not_run_it(check: str) -> None:
    assert _is_kept_as_text(_loop(_COPY + check))


@pytest.mark.parametrize(
    "run",
    [
        'bash -o pipefail "$here/other.sh"',
        'bash -eo pipefail "$here/other.sh" "$tmp/$name.sh"',
        'bash +e "$here/other.sh"',
        'bash -O extglob +x "$here/other.sh" "$piece"',
        "bash +e -o pipefail other.sh",
    ],
)
def test_another_file_a_shell_runs_changes_nothing(run: str) -> None:
    assert _is_kept_as_text(_loop(run))
    assert _is_kept_as_text(_loop(_COPY + run))


@pytest.mark.parametrize(
    "run",
    [
        'bash "$tmp/$name.sh"',
        'bash -v "$tmp/$name.sh"',
        'bash +n "$tmp/$name.sh"',
        'bash -n +n "$tmp/$name.sh"',
        'bash -vn +vn "$tmp/$name.sh"',
        'bash -n -i "$tmp/$name.sh"',
        'bash -ni "$tmp/$name.sh"',
        'bash -norc "$tmp/$name.sh"',
        'bash --norc "$tmp/$name.sh"',
        'bash -noprofile "$tmp/$name.sh"',
        'bash -o pipefail "$tmp/$name.sh"',
        'bash -eo pipefail "$tmp/$name.sh"',
        'bash +o noexec "$tmp/$name.sh"',
        'bash -n +o noexec "$tmp/$name.sh"',
        'bash -O extglob "$tmp/$name.sh"',
        'bash +e "$tmp/$name.sh"',
        'bash -n "$tmp/$name.sh" && bash "$tmp/$name.sh"',
        'bash -n "$tmp/$name.sh"; . "$tmp/$name.sh"',
    ],
)
def test_a_file_a_shell_runs_is_judged_whatever_options_it_has(run: str) -> None:
    assert not _is_kept_as_text(_loop(_COPY + run))


@pytest.mark.parametrize(("shell", "kept"), [("bash -n", True), ("bash", False)])
def test_a_changed_copy_may_be_checked_but_not_run(shell: str, kept: bool) -> None:
    function = f"""mutant() {{
  local name="$1" old="$2" new="$3"
  local copy="$tmp/lib-$name.sh"
  printf '%s' "${{lib%%"$old"*}}$new${{lib#*"$old"}}" > "$copy"
  {shell} "$copy" || fail "$name"
}}
"""
    loop = _loop('mutant "$name" "$old" "$new"', header="while IFS='~' read -r name old new; do")
    assert _is_kept_as_text(function + loop) is kept


def test_an_edit_that_runs_the_checked_file_gives_the_rows_back() -> None:
    before = _loop(_COPY + 'bash -n "$tmp/$name.sh"')
    after = _loop(_COPY + 'bash "$tmp/$name.sh"')
    assert rows_put_to_use(before, after) == "second\t  *) fail 'a?b' ;;\n"


@pytest.mark.parametrize(
    ("function", "kept"),
    [
        ('run_it() {\n  local a=$1\n  printf "%s" "$a"\n}\n', True),
        ("run_it() {\n  local a=$1\n  cat $a\n}\n", False),
        ("function run_it {\n  cat $2\n}\n", False),
        ('run_it() { eval "$2"; }\n', False),
        ('run_it() { bash -c "$*"; }\n', False),
        ("run_it() { bash; }\n", False),
        ('run_it() { echo "$2"; }\nlate() { cat $(run_it a b); }\n', False),
        ('run_it() { echo "$2"; }\nlate() { x=$(run_it a b); cat $x; }\n', False),
        ('run_it() { echo "$2"; }\nlate() { x=$(run_it a b); echo "$x"; }\n', True),
        ('other() { cat $1; }\nrun_it() { echo "$1"; }\n', True),
        ('other() { cat $1; }\nrun_it() { other "$1"; }\n', False),
        ('other() { cat $1; }\nrun_it() { x=$(other "$1"); }\n', False),
    ],
)
@pytest.mark.parametrize("first", [True, False], ids=["function-first", "function-last"])
def test_a_function_of_the_script_is_followed(function: str, kept: bool, first: bool) -> None:
    loop = _loop('run_it "$name" "$piece"')
    script = function + loop if first else loop + function
    assert _is_kept_as_text(script) is kept


@pytest.mark.parametrize(
    "header",
    [
        "while read -r name piece; do",
        "while read -r name piece\ndo",
        "while IFS= read -r name piece || [[ -n $name ]]; do",
        'while IFS= read -r name piece || [ -n "$name" ]; do',
    ],
)
def test_the_usual_openings_of_the_loop_are_known(header: str) -> None:
    assert _is_kept_as_text(_loop('use "$piece"', header=header))
    assert not _is_kept_as_text(_loop("cat $piece", header=header))


def test_a_loop_without_a_name_reads_into_reply() -> None:
    header = "while read -r; do"
    assert _is_kept_as_text(_loop('use "$REPLY"', header=header))
    assert not _is_kept_as_text(_loop("cat $REPLY", header=header))


def test_the_loop_around_an_inner_one_is_found() -> None:
    inner = 'for x in 1 2; do\n  use "$x" "$piece"\ndone'
    assert _is_kept_as_text(_loop(inner))
    assert not _is_kept_as_text(_loop("for x in 1 2; do\n  cat $piece\ndone"))


@pytest.mark.parametrize(
    "script",
    [
        f'while read -r a; do use "$a"; done <<ROWS\n{_ROWS}ROWS\n',
        f"while read -r a; do use \"$a\"; done <<'ROWS' | bash\n{_ROWS}ROWS\n",
        f"while read -r a; do use \"$a\"; done <<'ROWS'\n{_ROWS}",
        f"while true; do bash; done <<'ROWS'\n{_ROWS}ROWS\n",
        f"while read -ra a; do use \"$a\"; done <<'ROWS'\n{_ROWS}ROWS\n",
        f"use \"$a\"; done <<'ROWS'\n{_ROWS}ROWS\n",
        f"bash <<'ROWS'\n{_ROWS}ROWS\n",
    ],
    ids=[
        "delimiter-without-quotes",
        "loop-piped-on",
        "no-closing-line",
        "not-a-read-loop",
        "read-into-a-list",
        "a-part-of-a-loop",
        "given-to-a-shell",
    ],
)
def test_any_other_here_document_is_left_as_it_is(script: str) -> None:
    assert row_globs_blanked(script) == script


def test_a_name_without_a_star_stays_in_the_row() -> None:
    script = "while read -r a; do use \"$a\"; done <<'ROWS'\nx*|name.tok *.tok\nROWS\n"
    assert "\n__|name.tok _____\n" in row_globs_blanked(script)


def test_rows_an_edit_puts_to_use_are_given_back() -> None:
    before, after = _loop('use "$piece"'), _loop("cat $piece")
    assert rows_put_to_use(before, after) == "second\t  *) fail 'a?b' ;;\n"
    assert rows_put_to_use(before, before) == ""
    assert rows_put_to_use(after, after) == ""


def test_a_row_the_same_edit_removes_is_not_given_back() -> None:
    after = _loop("cat $piece").replace("second\t  *) fail 'a?b' ;;\n", "")
    assert rows_put_to_use(_loop('use "$piece"'), after) == ""


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "script",
    [
        _loop("bash -l " * 12_000),
        _loop("${a:-" * 12_000),
        _loop("$(" * 12_000),
        _loop("bash x " * 12_000),
        _loop("bash" + " -n" * 40_000),
        _loop("bash" + " -o x" * 30_000),
        _loop("bash -" + "no" * 60_000),
        _loop("f() { " * 12_000),
        _loop("a=$piece " * 12_000),
        _loop('echo "$piece" | ' * 8_000 + "sort"),
        "".join(_loop(f'use "$piece" "$name" {number}') for number in range(1_500)),
        "".join(f'f{n}() {{\n  f{n + 1} "$1"\n}}\n' for n in range(5_000)) + _loop('f0 "$piece"'),
    ],
    ids=[
        "shell-option",
        "brace",
        "substitution",
        "shell",
        "check-options",
        "option-values",
        "option-letters",
        "function",
        "use",
        "pipe",
        "loops",
        "calls",
    ],
)
def test_a_long_script_is_read_in_linear_time(script: str) -> None:
    started = time.process_time()
    row_globs_blanked(script)
    assert time.process_time() - started < scaled_cpu_seconds(3)
