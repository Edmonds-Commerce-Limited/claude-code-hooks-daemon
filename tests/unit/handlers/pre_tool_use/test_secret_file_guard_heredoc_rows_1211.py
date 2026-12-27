"""A star in a row that a ``while read`` loop keeps as text names no file (GitHub #1211).

A lone star reaches a protected file only when one lies in the folder and its name is not hidden, so
every test has one there.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "x." + "sec" + "ret"
_OLD_ROW = "first\tparse\tlocal x=1\tlocal x=2\n"
_STAR_ROW = 'second\tparse\t  *) fail "unknown option" ;;\t  *) : ;;\n'
_BODY = 'run_mutant "$name" "$group" "$piece" "$repl"'
_REPLACES = (
    'copy="${source//"$piece"/"$repl"}"\n  printf "%s" "$copy" > "$target"\n  echo "$name $group"'
)


def _script(body: str = _BODY, rows: str = _OLD_ROW, *, before: str = "") -> str:
    return (
        f"#!/usr/bin/env bash\n{before}"
        f"while IFS=$'\\t' read -r name group piece repl; do\n  {body}\n"
        f"done <<'MUTANTS'\n{rows}MUTANTS\n"
    )


@contextmanager
def folder_with_a_protected_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "project"
    (root / ".claude").mkdir(parents=True)
    (root / _PROTECTED).write_text("x\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with folder_with_a_protected_file(tmp_path, monkeypatch) as root:
        yield root


def test_the_folder_makes_a_lone_star_a_find(folder: Path) -> None:
    assert _is_denied(folder, "Write", content="#!/usr/bin/env bash\ncat *\n")


def _is_denied(folder: Path, tool: str, **tool_input: str) -> bool:
    handler = SecretFileGuardHandler()
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": {"file_path": str(folder / "a.sh"), **tool_input},
        "cwd": str(folder),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


def _edit_is_denied(folder: Path, text: str, old: str, new: str) -> bool:
    (folder / "a.sh").write_text(text)
    return _is_denied(folder, "Edit", old_string=old, new_string=new)


@pytest.mark.parametrize("body", [_BODY, _REPLACES], ids=["helper", "replacement-and-printf"])
def test_a_star_row_is_allowed(folder: Path, body: str) -> None:
    script = _script(body)
    fragment = f"done <<'MUTANTS'\n{_OLD_ROW}"
    assert not _edit_is_denied(folder, script, fragment, fragment + _STAR_ROW)
    assert not _edit_is_denied(folder, script, _OLD_ROW, _OLD_ROW + _STAR_ROW)
    assert not _is_denied(folder, "Write", content=_script(body, _OLD_ROW + _STAR_ROW))


#: The shape of a real mutation test: it changes one line of a library by each row and runs itself.
_OPENING = "done <<'MUTANTS'\n"
_MUTATION_TEST = r"""#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
nl=$'\n'
library=$(cat "$here/lib.sh")
show() {
  cat "$1"
}
cat > "$tmp/plain" <<'EOF'
name=one
EOF
cat > "$tmp/filled" <<EOF
home=$here and $name
EOF
show "$tmp/plain"
while IFS=$'\t' read -r name group piece repl; do
  piece=${piece//<NL>/$nl}
  repl=${repl//<NL>/$nl}
  out=${library/"$piece"/"$repl"}
  printf '%s\n' "$out" >"$tmp/$name.sh"
  if LIB_UNDER_TEST="$tmp/$name.sh" bash "$0" "$group" >"$tmp/log" 2>&1; then
    echo "$name survived"
    survivors=$((survivors + 1))
  fi
""" f"{_OPENING}{_OLD_ROW}MUTANTS\n"
_MORE_ROWS = (
    "second\tparse\tshift 2\tshift\n"
    'third\tparse\t  *) fail "unknown\t  *) : "x\n'
    "fourth\tparse\tif<NL>then\tif\n"
    "fifth\tparse\t[[ $a == * ]]\ttrue\n"
)


def test_the_rows_of_a_mutation_test_may_hold_stars(folder: Path) -> None:
    cut = _OLD_ROW[: len(_OLD_ROW) // 2]
    assert not _edit_is_denied(folder, _MUTATION_TEST, _OPENING + cut, _OPENING + _MORE_ROWS + cut)
    assert _edit_is_denied(
        folder, _MUTATION_TEST, _OPENING + cut, f"cat *\n{_OPENING}{_MORE_ROWS}{cut}"
    )
    whole = _MUTATION_TEST.replace(_OPENING, _OPENING + _MORE_ROWS)
    assert not _is_denied(folder, "Write", content=whole)
    for old, new in (
        ('out=${library/"$piece"/"$repl"}', "out=$(echo $piece)"),
        ('out=${library/"$piece"/"$repl"}', 'eval "$piece"'),
        ('echo "$name survived"', 'source "$tmp/$name.sh"'),
    ):
        used = _MUTATION_TEST.replace(old, new)
        assert used != _MUTATION_TEST
        assert _edit_is_denied(folder, used, _OPENING + cut, _OPENING + _MORE_ROWS + cut)


@pytest.mark.parametrize(
    ("line", "refused"),
    [('bash -n "$tmp/$name.sh"', False), ('bash "$tmp/$name.sh"', True)],
    ids=["syntax-check", "run"],
)
def test_a_changed_copy_may_be_checked_but_not_run(folder: Path, line: str, refused: bool) -> None:
    runs_itself = '  if LIB_UNDER_TEST="$tmp/$name.sh"'
    script = _MUTATION_TEST.replace(runs_itself, f"  {line}\n{runs_itself}")
    assert script != _MUTATION_TEST
    row = "second\tparse\tcat *\tx\n"
    assert _edit_is_denied(folder, script, _OPENING, _OPENING + row) is refused
    whole = _script(f'echo "$piece" > "$tmp/$name.sh"\n  {line}', _OLD_ROW + row)
    assert _is_denied(folder, "Write", content=whole) is refused


@pytest.mark.parametrize(
    "body",
    ["cat $piece", 'eval "$piece"', 'bash -c "$piece"', 'echo "$piece" | bash', "bash"],
    ids=["no-quotes", "eval", "shell-program", "printed-to-a-shell", "rows-to-a-shell"],
)
def test_a_star_row_the_shell_expands_stays_refused(folder: Path, body: str) -> None:
    row = "second\tparse\tcat *\tx\n"
    script = _script(body)
    fragment = f"done <<'MUTANTS'\n{_OLD_ROW}"
    assert _edit_is_denied(folder, script, fragment, fragment + row)
    assert _is_denied(folder, "Write", content=_script(body, _OLD_ROW + row))


def test_rows_given_to_a_shell_stay_refused(folder: Path) -> None:
    script = "#!/usr/bin/env bash\nbash <<'MUTANTS'\necho a\nMUTANTS\n"
    fragment = "bash <<'MUTANTS'\necho a\n"
    assert _edit_is_denied(folder, script, fragment, fragment + "cat *\n")


@pytest.mark.parametrize("body", [_BODY, 'cat "$piece"'], ids=["helper", "read-by-the-loop"])
def test_a_row_that_names_a_protected_file_stays_refused(folder: Path, body: str) -> None:
    row = f"second\tparse\t{_PROTECTED}\t*\n"
    script = _script(body)
    assert _edit_is_denied(folder, script, _OLD_ROW, _OLD_ROW + row)
    assert _is_denied(folder, "Write", content=_script(body, _OLD_ROW + row))


@pytest.mark.parametrize(
    ("old", "new"),
    [('"$piece"', "$piece"), (_BODY, 'eval "$piece"')],
    ids=["quotes-taken-away", "given-to-eval"],
)
def test_an_edit_that_puts_a_star_row_to_use_is_refused(folder: Path, old: str, new: str) -> None:
    script = _script(rows=_OLD_ROW + "second\tparse\tcat *\tx\n")
    assert _edit_is_denied(folder, script, old, new)


def test_an_edit_elsewhere_beside_a_star_row_is_allowed(folder: Path) -> None:
    script = _script(rows=_OLD_ROW + _STAR_ROW, before="count=0\n")
    assert not _edit_is_denied(folder, script, "count=0", "count=1")


def test_a_star_outside_the_rows_is_judged_as_before(folder: Path) -> None:
    script = _script(rows=_OLD_ROW + _STAR_ROW)
    assert _is_denied(folder, "Write", content=script + "cat *\n")


@pytest.mark.parametrize("body", [_BODY, _REPLACES], ids=["helper", "replacement-and-printf"])
def test_the_same_loop_typed_as_a_command_is_allowed(folder: Path, body: str) -> None:
    typed = _script(body, _OLD_ROW + _STAR_ROW).partition("\n")[2]
    assert not _is_denied(folder, "Bash", command=typed)


@pytest.mark.parametrize("body", ["cat $piece", 'eval "$piece"', "bash"])
def test_a_typed_loop_that_puts_the_row_to_use_stays_refused(folder: Path, body: str) -> None:
    typed = _script(body, _OLD_ROW + _STAR_ROW).partition("\n")[2]
    assert _is_denied(folder, "Bash", command=typed)
