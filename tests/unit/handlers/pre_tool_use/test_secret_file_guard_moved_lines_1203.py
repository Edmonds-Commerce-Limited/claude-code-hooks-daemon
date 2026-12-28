"""An Edit that only moves or removes lines of a script adds no read to it (GitHub #1203)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_LOOP = 'for f in "$d"/.*tok; do\n  use "$f"\ndone\n'
_CHECK = "[[ -n $n ]] || return 1\n"
_OLD = _LOOP + _CHECK
_FILE = f"#!/usr/bin/env bash\npick() {{\n{_OLD}}}\n"


def _is_denied(
    tmp_path: Path, old: str, new: str, *, text: str = _FILE, replace_all: bool = False
) -> bool:
    script = tmp_path / "a.sh"
    script.write_text(text)
    handler = SecretFileGuardHandler()
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(script),
            "old_string": old,
            "new_string": new,
            "replace_all": replace_all,
        },
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize(
    "new",
    [
        _CHECK + _LOOP,
        _LOOP,
        f"\n{_CHECK}\n{_LOOP}\n",
        _CHECK + _LOOP.replace("\n", "\n  "),
    ],
    ids=["moved", "check-removed", "blank-lines-added", "indented"],
)
def test_lines_that_only_move_are_allowed(tmp_path: Path, new: str) -> None:
    assert not _is_denied(tmp_path, _OLD, new)


@pytest.mark.parametrize(
    "new",
    [
        _CHECK + _LOOP + _LOOP,
        _CHECK + _LOOP + "cat .*abc\n",
        _CHECK + _LOOP.replace("tok", "abc"),
        _CHECK + _LOOP.replace("use", "cat"),
        _CHECK + 'cat "$d"/.*tok\n',
        _CHECK + _LOOP.replace("done", "done | xargs cat"),
    ],
    ids=[
        "loop-twice",
        "second-pattern",
        "another-pattern",
        "another-command",
        "printed-instead",
        "handed-on",
    ],
)
def test_a_new_line_is_judged_as_before(tmp_path: Path, new: str) -> None:
    assert _is_denied(tmp_path, _OLD, new)


def test_an_old_text_that_occurs_twice_is_judged_as_before(tmp_path: Path) -> None:
    twice = _FILE + _FILE.removeprefix("#!/usr/bin/env bash\n")
    assert _is_denied(tmp_path, _OLD, _CHECK + _LOOP, text=twice)
    assert not _is_denied(tmp_path, _OLD, _CHECK + _LOOP, text=twice, replace_all=True)


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("cat <<'EOF' > note.txt\n", "EOF\n"), ("note='one\n", "two'\n"), ('note="one\n', 'two"\n')],
    ids=["here-document", "single-quotes", "double-quotes"],
)
def test_a_line_that_moves_out_of_a_text_is_judged(
    tmp_path: Path, opening: str, closing: str
) -> None:
    line = 'cat "$d"/.*tok\n'
    text = f"#!/usr/bin/env bash\n{_LOOP}{opening}{line}{closing}"
    assert _is_denied(tmp_path, opening + line + closing, opening + closing + line, text=text)


def test_text_that_was_no_command_before_is_judged(tmp_path: Path) -> None:
    text = "#!/usr/bin/env bash\ncat <<'EOF' > note.txt\ncat .*abc\nEOF\n"
    assert _is_denied(
        tmp_path, "cat <<'EOF' > note.txt\ncat .*abc\nEOF\n", "cat .*abc\n", text=text
    )


_NAMED = "local n=$1\n"
_WITH_NAME = f"#!/usr/bin/env bash\npick() {{\n{_NAMED}{_OLD}}}\n"


def test_a_check_is_copied_above_the_loop_and_the_old_one_taken_out(tmp_path: Path) -> None:
    both = _NAMED + _CHECK + _LOOP + _CHECK
    assert not _is_denied(tmp_path, _NAMED + _OLD, both, text=_WITH_NAME)
    text = _WITH_NAME.replace(_NAMED + _OLD, both)
    assert not _is_denied(tmp_path, both, _NAMED + _CHECK + _LOOP, text=text)


def test_the_check_alone_is_allowed_as_well(tmp_path: Path) -> None:
    opening = "pick() {\n"
    assert not _is_denied(tmp_path, opening, opening + _CHECK)


@pytest.mark.parametrize(
    "line",
    [
        "[ -d a ] || exit 2",
        'test -n "$n" && return',
        "[[ -n $n ]] || { echo 'no name' >&2; return 1; }",
        "echo 'one two'",
        "# what the loop is for",
    ],
)
def test_a_line_that_only_checks_or_prints_may_come_with_the_loop(
    tmp_path: Path, line: str
) -> None:
    assert not _is_denied(tmp_path, _OLD, f"{line}\n{_OLD}")


@pytest.mark.parametrize(
    "new",
    [
        "d=b\n" + _OLD,
        "cd b\n" + _OLD,
        "pushd b\n" + _OLD,
        "shopt -s dotglob\n" + _OLD,
        "set -- b\n" + _OLD,
        "trap 'use a' EXIT\n" + _OLD,
        'use() { cat -- "$1"; }\n' + _OLD,
        "alias use=cat\n" + _OLD,
        'eval "$n"\n' + _OLD,
        ". ./b.sh\n" + _OLD,
        "source b.sh\n" + _OLD,
        "read -r d\n" + _OLD,
        "printf -v d b\n" + _OLD,
        "echo a > b\n" + _OLD,
        'echo "$(use b)"\n' + _OLD,
        "echo a | use\n" + _OLD,
        _OLD + 'cat "$f"\n',
        _LOOP.replace("done", "done > b") + _CHECK,
        "if true; then\n" + _LOOP + "fi | xargs cat\n" + _CHECK,
    ],
    ids=[
        "value",
        "folder",
        "folder-kept",
        "shell-option",
        "arguments",
        "trap",
        "function",
        "alias",
        "text-run",
        "dot",
        "source",
        "read",
        "printf-value",
        "file",
        "substitution",
        "pipe",
        "loop-variable",
        "loop-to-a-file",
        "group-handed-on",
    ],
)
def test_any_other_line_beside_the_loop_is_judged_as_before(tmp_path: Path, new: str) -> None:
    assert _is_denied(tmp_path, _OLD, new)


def test_a_check_the_file_gives_another_meaning_is_judged_as_before(tmp_path: Path) -> None:
    text = _FILE + 'echo() { cat -- "$1"; }\n'
    assert _is_denied(tmp_path, _OLD, f"echo a\n{_OLD}", text=text)


@pytest.mark.parametrize(
    "line",
    ['test() { cat -- "$1"; }', "function echo { :; }", "alias ll=ls", "# an alias"],
)
def test_lines_that_only_move_are_allowed_whatever_the_file_names(
    tmp_path: Path, line: str
) -> None:
    text = f"{_FILE}{line}\n"
    assert not _is_denied(tmp_path, _OLD, _CHECK + _LOOP, text=text)
    assert not _is_denied(tmp_path, _OLD, _LOOP, text=text)


@pytest.mark.parametrize("line", ["# no alias here", "# echo() isn't used", "use a # alias"])
def test_a_comment_gives_no_check_another_meaning(tmp_path: Path, line: str) -> None:
    assert not _is_denied(tmp_path, _OLD, f"echo a\n{_OLD}", text=f"{_FILE}{line}\n")


@pytest.mark.parametrize(
    "line",
    [
        "echo ${d:=b}",
        'echo "${d=b}"',
        ': "${d:=b}"',
        '[[ -n "${n:-${d:=b}}" ]] || return 1',
        "echo $[d=1]",
        'echo "${a[d=1]}"',
        'echo "${n:d++}"',
        "[[ d=1 -eq 1 ]] || return 1",
        "[[ -v a[d=1] ]] || return 1",
        "echo ${n@P}",
    ],
)
def test_a_check_that_sets_a_value_is_judged_as_before(tmp_path: Path, line: str) -> None:
    assert _is_denied(tmp_path, _OLD, f"{line}\n{_OLD}")


_FAIL = 'fail() { echo "$1" >&2; }\n'
_FAIL_ON_LINES = 'fail() {\n  printf "%s\\n" "$1" >&2\n  return 1\n}\n'
_OF_NAME = 'if ! [[ "$n" =~ ^[A-Za-z0-9_-]+$ ]]; then\n'


def _block(*inside: str, test: str = _OF_NAME) -> str:
    """A comment, a check of ``$n`` with ``inside`` as its lines, and an empty line."""
    lines = "".join(f"  {line}\n" for line in inside)
    return f"# a name is one plain word\n{test}{lines}fi\n\n"


@pytest.mark.parametrize(
    "block",
    [
        _block("echo 'no name' >&2", "return 1"),
        _block("printf '%s\\n' 'no name' >&2", "return 1"),
        _block('printf "no name: %s\\n" "$n" >&2', "return 1"),
        _block("echo a", "return 1", "else", "echo b"),
        _block("return 1", test="if [ -z $n ]; then\n"),
        '[[ "$n" =~ ^[A-Za-z0-9_-]+$ ]] || { echo a >&2; return 1; }\n',
        '[[ "$n" =~ ^[A-Za-z0-9_-]+$ ]] || { printf a >&2; return 1; }\n',
        "if [[ -n $n ]]; then return 1; fi\n",
    ],
)
def test_a_block_that_only_checks_and_prints_may_come_with_the_loop(
    tmp_path: Path, block: str
) -> None:
    assert not _is_denied(tmp_path, _OLD, block + _OLD)


@pytest.mark.parametrize("function", [_FAIL, _FAIL_ON_LINES], ids=["one-line", "lines"])
@pytest.mark.parametrize(
    "block",
    [
        _block('fail "no name: $n"', "return 1"),
        '[[ "$n" =~ ^[A-Za-z0-9_-]+$ ]] || { fail "no name"; return 1; }\n',
        "[[ -n $n ]] || fail 'no name'\n",
    ],
    ids=["block", "one-line", "alone"],
)
def test_a_function_of_the_script_that_only_prints_may_be_called(
    tmp_path: Path, function: str, block: str
) -> None:
    text = _FILE.replace("pick()", f"{function}pick()")
    assert not _is_denied(tmp_path, _OLD, block + _OLD, text=text)


@pytest.mark.parametrize(
    "line",
    [
        'cat "$d"/.*abc',
        'cat "$n"',
        "read -r n",
        "n=b",
        "local d=b",
        "cd b",
        "printf -v d b",
        "printf '-v' d b",
        "printf $n d b",
        'printf "$n" d b',
        "echo a > b",
        "fail 'no name'",
        "done",
        "while true; do",
        "if cat b; then",
        "! cat b",
    ],
)
def test_another_line_inside_the_block_is_judged_as_before(tmp_path: Path, line: str) -> None:
    assert _is_denied(tmp_path, _OLD, _block(line, "return 1") + _OLD)


@pytest.mark.parametrize(
    "functions",
    [
        'fail() { cat "$1"; }\n',
        'fail() { echo "$1" >&2; cat b; }\n',
        'fail() {\n  echo "$1"\n  d=$1\n}\n',
        'fail() { echo "$1" > b; }\n',
        'fail() { echo "$1" | use; }\n',
        'fail() { echo "$(use "$1")"; }\n',
        'fail() { printf -v d "$1"; }\n',
        "fail() { use b; }\nuse() { echo a; }\n",
        _FAIL + _FAIL,
        _FAIL + 'fail() { cat "$1"; }\n',
        _FAIL + "unset -f fail\n",
        _FAIL + "alias fail=cat\n",
        _FAIL + 'echo() { cat -- "$1"; }\n',
    ],
)
def test_a_function_that_does_more_or_is_not_certain_is_judged_as_before(
    tmp_path: Path, functions: str
) -> None:
    text = _FILE.replace("pick()", f"{functions}pick()")
    assert _is_denied(tmp_path, _OLD, _block("fail a", "return 1") + _OLD, text=text)


def test_a_function_the_same_edit_changes_or_adds_is_judged_as_before(tmp_path: Path) -> None:
    text = _FILE.replace("pick()", f"{_FAIL}pick()")
    old = f"{_FAIL}pick() {{\n{_OLD}"
    check = "[[ -n $n ]] || fail 'no name'\n"
    assert not _is_denied(tmp_path, old, f"{_FAIL}pick() {{\n{check}{_OLD}", text=text)

    changed = _FAIL.replace("echo", "printf '%s'")
    assert _is_denied(tmp_path, old, f"{changed}pick() {{\n{check}{_OLD}", text=text)
    added = f"{_FAIL}pick() {{\n{check}{_OLD}"
    assert _is_denied(tmp_path, f"pick() {{\n{_OLD}", added)


_FOLDER = "cd tests\n"
_READS = 'cat "$d"/.*tok\n'


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("", ""),
        ("", "else\n  echo a\n"),
        ("  echo a\n", ""),
        ("  echo a\nelse\n", ""),
        ("  if true; then\n    echo a\n  fi\n", ""),
    ],
    ids=["alone", "else-behind", "print-in-front", "else-in-front", "block-in-front"],
)
def test_a_block_put_around_a_line_that_stays_is_judged_as_before(
    tmp_path: Path, before: str, after: str
) -> None:
    old = _FOLDER + _READS
    new = f'if [[ -z "$n" ]]; then\n{before}{_FOLDER}{after}fi\n{_READS}'
    assert _is_denied(tmp_path, old, new, text=f"#!/usr/bin/env bash\n{old}")


@pytest.mark.parametrize("end", ["&&", "||"])
def test_a_check_that_goes_on_in_a_line_that_stays_is_judged_as_before(
    tmp_path: Path, end: str
) -> None:
    old = _FOLDER + _READS
    new = f"[[ -n $n ]] {end}\n{old}"
    assert _is_denied(tmp_path, old, new, text=f"#!/usr/bin/env bash\n{old}")


@pytest.mark.parametrize(
    "check",
    [
        _block("echo a", "return 0"),
        "[[ -n $n ]] || return 0\n",
        "[[ -n $n ]] || { echo a; return 0; }\n",
        "[[ -n $n ]] ||\n  return 0\n",
    ],
    ids=["block", "one-line", "group", "two-lines"],
)
@pytest.mark.parametrize("move", [_FOLDER, "pushd tests\n", "go\n"], ids=["cd", "pushd", "called"])
def test_leaving_in_front_of_a_change_of_folder_is_judged_as_before(
    tmp_path: Path, check: str, move: str
) -> None:
    head = "#!/usr/bin/env bash\ngo() { cd tests; }\npick() {\n"
    old = f"{_LOOP}{move}"
    text = f"{head}{old}}}\npick\n{_READS}"
    assert _is_denied(tmp_path, old, check + old, text=text)


def test_a_change_of_folder_elsewhere_keeps_a_check_allowed(tmp_path: Path) -> None:
    text = f"#!/usr/bin/env bash\n{_FOLDER}pick() {{\n{_OLD}}}\ngo() {{\n{_FOLDER}}}\n"
    block = _block("echo a", "return 0")
    assert not _is_denied(tmp_path, _OLD, block + _OLD, text=text)
    assert not _is_denied(tmp_path, _OLD, "[[ -n $n ]] || exit 2\n" + _OLD, text=text)


@pytest.mark.parametrize(
    "line",
    [
        "eval 'fail() { cat a; }'",
        "eval 'fail() {\n  cat a\n}'",
        "eval 'unset -f fail'",
        "more='fail() { cat a; }'\neval \"$more\"",
    ],
    ids=["one-line", "lines", "taken-away", "value"],
)
def test_a_function_named_in_a_text_that_is_run_is_judged_as_before(
    tmp_path: Path, line: str
) -> None:
    text = _FILE.replace("pick()", f"{_FAIL}{line}\npick()")
    assert _is_denied(tmp_path, _OLD, _block("fail a", "return 1") + _OLD, text=text)


def test_a_text_that_is_run_and_names_no_function_changes_nothing(tmp_path: Path) -> None:
    text = _FILE.replace("pick()", f"{_FAIL}eval 'n=a'\npick()")
    assert not _is_denied(tmp_path, _OLD, _block("fail a", "return 1") + _OLD, text=text)


@pytest.mark.parametrize("check", [_block("continue"), "[[ -n $n ]] || break\n"])
@pytest.mark.parametrize("body", ["{check}use a\n" + _FOLDER, _FOLDER + "{check}use a\n"])
def test_leaving_a_loop_that_changes_the_folder_is_judged_as_before(
    tmp_path: Path, check: str, body: str
) -> None:
    text = f"#!/usr/bin/env bash\nfor n in a b; do\n{body}done\n{_READS}"
    old, new = f"{body}done\n{_READS}".format(check=""), f"{body}done\n{_READS}".format(check=check)
    assert _is_denied(tmp_path, old, new, text=text.format(check=""))


@pytest.mark.parametrize("added", ["else\n  echo a\n", "  echo a\nelse\n"])
def test_an_else_added_to_a_block_that_stays_is_judged_as_before(
    tmp_path: Path, added: str
) -> None:
    opening, rest = "if [[ -n $n ]]; then\n", f"fi\n{_READS}"
    before_it, behind_it = (_FOLDER, "") if added.startswith("else") else ("", _FOLDER)
    old = f"{opening}{before_it}{behind_it}{rest}"
    new = f"{opening}{before_it}{added}{behind_it}{rest}"
    assert _is_denied(tmp_path, old, new, text=f"#!/usr/bin/env bash\n{old}")


def test_a_line_that_stays_moved_into_an_added_block_is_judged_as_before(tmp_path: Path) -> None:
    old = f"{_FOLDER}echo a\n{_READS}"
    new = f"echo a\nif [[ -n $n ]]; then\n{_FOLDER}fi\n{_READS}"
    assert _is_denied(tmp_path, old, new, text=f"#!/usr/bin/env bash\n{old}")
