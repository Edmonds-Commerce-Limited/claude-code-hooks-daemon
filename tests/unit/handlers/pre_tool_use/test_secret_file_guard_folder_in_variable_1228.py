"""A star behind a folder in a variable is judged like the folder written out (GitHub #1228)."""

from __future__ import annotations

from pathlib import Path
from time import process_time

import pytest
from tests.load_scaling import scaled_cpu_seconds
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SHEBANG,
    _judge,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_READ = 'cat "$d"/*\n'
_IN_A_FUNCTION = "show() {\n" + _READ + "}\n"
_TESTED = 'if [[ -z "$n" ]]; then\n'
_LONG = 150
_LONG_SECONDS = 5.0
_ELSEWHERE = 'n=$(date)\necho "$n"\n'


@pytest.fixture
def folders(project: Path) -> Path:
    """The project, whose root holds a protected file, with two folders that hold none."""
    for folder in ("tests", "docs"):
        (project / folder).mkdir()
        (project / folder / "a.md").touch()
    return project


def _is_write_denied(root: Path, script: str) -> bool:
    return _write(root, script) == Decision.DENY


def _is_edit_denied(root: Path, before: str, old: str, new: str) -> bool:
    script = root / "scripts" / "x.bash"
    script.write_text(_SHEBANG + before)
    fields = {"file_path": str(script), "old_string": old, "new_string": new}
    return _judge(root, "Edit", fields) == Decision.DENY


_REFUSED = {
    "plain": "d=.\n" + _READ,
    "in-one-branch": 'd=tests\nif [[ -n "$n" ]]; then\n  d=.\nfi\n' + _READ,
    "one-of-two": 'if [[ -n "$n" ]]; then\n  d=.\nelse\n  d=docs\nfi\n' + _READ,
    "loop-over-it": 'd=.\nfor f in "$d"/*; do\n  cat "$f"\ndone\n',
    "local": "show() {\n  local d=.\n  " + _READ + "}\nshow\n",
    "from-outside": "d=.\n" + _IN_A_FUNCTION + "show\n",
    "behind-it-in-a-loop": "d=tests\nwhile true; do\n" + _READ + "d=.\ndone\n",
    "loop-of-folders": "for d in . tests; do\n" + _READ + "done\n",
    "export-quoted": 'export d="."\n' + _READ,
    "readonly": "readonly d=.\n" + _READ,
    "declare": "declare d=.\n" + _READ,
    "set-in-a-function": "pick() {\n  d=.\n}\npick\n" + _READ,
    "dot-in-front-of-a-block": 'd=.\nif [[ -n "$n" ]]; then\n  d=tests\nfi\n' + _READ,
    "never-called": "d=.\n" + _IN_A_FUNCTION,
    "set-in-front-of-a-return": (
        f"pick() {{\n  {_TESTED}d=.\nreturn\nfi\nd=tests\n}}\npick\n{_READ}"
    ),
    "exit-in-brackets": f"d=tests\n{_TESTED}d=.\n( exit 1 )\nfi\n{_READ}",
    "exit-at-times": f"d=tests\n{_TESTED}d=.\ntest -f x || exit 1\nfi\n{_READ}",
    "exit-in-a-pipe": f"d=tests\n{_TESTED}d=.\nexit 1 | cat\nfi\n{_READ}",
    "exit-in-a-group-at-times": f"d=.\ntest -f x || {{ echo a; exit 1; }}\n{_READ}",
    "exit-that-is-a-function": f"exit() {{\n  echo a\n}}\nd=.\nexit 1\n{_READ}",
    "harmless-at-times": f"d=.\n[[ -n $1 ]] && d=tests\n{_READ}",
}
_ALLOWED = {
    "no-star-that-fits": 'd=.\ncat "$d"/*.log\ngrep -l x "$d"/*.md\n',
    "harmless-folder": 'd=tests\ncat "$d"/*\ncat "${d}"/*\n',
    "argument": "d=$1\n" + _READ,
    "made-by-a-command": "d=$(mktemp -d)\n" + _READ,
    "home": "d=$HOME/x\n" + _READ,
    "typed": "read -r d\n" + _READ,
    "two-harmless": 'if [[ -n "$n" ]]; then\n  d=tests\nelse\n  d=docs\nfi\n' + _READ,
    "every-branch": 'd=.\nif [[ -n "$n" ]]; then\n  d=tests\nelse\n  d=docs\nfi\n' + _READ,
    "case-with-a-rest": 'd=.\ncase "$n" in\na) d=tests ;;\n*) d=docs ;;\nesac\n' + _READ,
    "arm-of-a-case": 'd=.\ncase "$n" in\n"$d"/*) echo a ;;\nesac\n',
    "front-cut-off": 'd=.\necho "${n#"$d"/}"\n',
    "quoted": "d=.\necho '\"$d\"/*'\n",
    "comment": 'd=.\n# cat "$d"/*\n',
    "own-value": 'a() {\n  local d=.\n  ls "$d"\n}\nb() {\n  local d=tests\n  '
    + _READ
    + "}\na\nb\n",
    "set-again": "d=.\nd=tests\n" + _READ,
    "last-value-unknown": "d=.\nd=$(mktemp -d)\n" + _READ,
    "for-one-command": "d=. true\n" + _READ,
    "in-brackets": "(\n  d=.\n)\n" + _READ,
    "after-the-last-call": _IN_A_FUNCTION + "show\nd=.\n",
    "branch-that-exits": f'd=tests\n{_TESTED}d=.\necho "$d"\nexit 1\nfi\n{_READ}',
    "branch-that-returns": (
        f"show() {{\n  local d=tests\n  {_TESTED}d=.\nreturn 1\nfi\n{_READ}}}\nshow\n"
    ),
    "group-that-exits": f"d=tests\ntest -f x || {{ d=.; exit 1; }}\n{_READ}",
    "function-that-exits": (f"stop() {{\n  exit 1\n}}\nd=tests\n{_TESTED}d=.\nstop\nfi\n{_READ}"),
    "bare-local": "d=.\nshow() {\n  local d\n  " + _READ + "}\nshow\n",
}
_FOLDER_WORD = ('"$d"', '"${d}"', "$d")


@pytest.mark.parametrize("script", _REFUSED.values(), ids=_REFUSED)
def test_a_folder_that_holds_a_protected_file_is_refused(folders: Path, script: str) -> None:
    assert _is_write_denied(folders, script)


@pytest.mark.parametrize("script", _ALLOWED.values(), ids=_ALLOWED)
def test_what_can_read_no_protected_file_is_allowed(folders: Path, script: str) -> None:
    # The same script with a read of the root in it: what is allowed is not only not looked at.
    assert _is_write_denied(folders, script + 'e=.\ncat "$e"/*\n')

    assert not _is_write_denied(folders, script)


@pytest.mark.parametrize(
    "line",
    [
        "cat {}/*",
        "ls -d {}/*",
        "rm -f {}/*",
        "mv {}/* old/",
        "grep -l x {}/*",
        "cd tests\ncat {}/*",
        'for f in {}/*; do echo "$f"; done',
    ],
)
@pytest.mark.parametrize("folder", [".", "tests"])
def test_the_answer_is_the_one_of_the_written_out_form(
    folders: Path, line: str, folder: str
) -> None:
    written_out = _is_write_denied(folders, line.format(folder) + "\n")
    for word in _FOLDER_WORD:
        script = f"d={folder}\n{line.format(word)}\n"
        assert _is_write_denied(folders, script) == written_out, word


def test_an_edit_elsewhere_judges_no_read_that_stood_there(folders: Path) -> None:
    before = "d=.\n" + _READ + "echo a\n"
    assert not _is_edit_denied(folders, before, "echo a\n", _ELSEWHERE)


def test_an_edit_that_changes_the_folder_in_front_of_a_read_is_judged(folders: Path) -> None:
    assert _is_edit_denied(folders, "d=tests\n" + _READ, "d=tests\n", "d=.\n")
    assert not _is_edit_denied(folders, "d=tests\n" + _READ, "d=tests\n", "d=docs\n")


def test_an_edit_that_adds_the_read_is_judged(folders: Path) -> None:
    assert _is_edit_denied(folders, "d=.\necho a\n", "echo a\n", "echo a\n" + _READ)


@pytest.mark.parametrize(
    "wrapped",
    [
        f"{_TESTED}  d=tests\nfi\n",
        f"{_TESTED}  echo a\nelse\n  d=tests\nfi\n",
    ],
    ids=["then", "else"],
)
def test_an_edit_after_which_the_folder_is_only_set_at_times_is_judged(
    folders: Path, wrapped: str
) -> None:
    before = "d=.\nd=tests\n" + _READ
    assert not _is_write_denied(folders, before)
    assert _is_write_denied(folders, f"d=.\n{wrapped}{_READ}")

    assert _is_edit_denied(folders, before, "d=tests\n", wrapped)


@pytest.mark.perf_sweep
def test_a_long_script_is_judged_in_time(folders: Path) -> None:
    block = (
        f'{_TESTED}  d=tests\nelse\n  d=docs\nfi\n{_READ}show_NR() {{\n  echo "$d"\n}}\nshow_NR\n'
    )
    script = "".join(block.replace("NR", str(at)) for at in range(_LONG))
    before = process_time()
    assert not _is_write_denied(folders, script)
    assert process_time() - before < scaled_cpu_seconds(_LONG_SECONDS)

    # Control: the whole of it is read, to the last line.
    assert _is_write_denied(folders, script + "d=.\n" + _READ)
