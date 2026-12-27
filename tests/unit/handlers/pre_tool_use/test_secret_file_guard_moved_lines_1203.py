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
