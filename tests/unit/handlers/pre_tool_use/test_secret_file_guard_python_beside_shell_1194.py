"""A product in Python code is no file pattern, whatever hands the program on (GitHub #1194).

The project root holds protected files, so any star read as a glob is refused.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_text_is_no_glob_1132 import (
    _wrote,
    project,
    top_level,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_ = (project, top_level)

_LINES = [
    "total = count * size",
    "total *= count * size",
    "def area(count, size):\n    return (count * size, 1)",
    "print(count * size)",
    "total = sum(\n    n * size\n    for n in rows\n)",
    "if count * size > 9:\n    total = [n * size for n in rows]",
]
_CLIENT = 'out="$(python3 -I -c \'{}\' "$a" "$b" "$c" "$d" 2>&1)" || fail "no sum"'
_FORMS = [
    "python3 - <<PY\n{}\nPY",
    "python3 - <<PY\nhome = '$HOME'\n{}\nPY",
    "python3 - <<'PY'\n{}\nPY",
    'python3 -c "{}"',
    'python3 -c "name = \\"x\\"\n{}"',
    "python3 -c '{}'",
    "python3 -c '{}' || fail x",
    "out=$(python3 -c '{}')",
    "out=\"$(python3 -c '{}')\"",
    'out="$(python3 - <<PY\n{}\nPY\n)"',
    "PY=python3\n$PY - <<'E'\n{}\nE",
    "run() {{ python3 - \"$@\"; }}\nrun <<'E'\n{}\nE",
    "program='{}'\npython3 -c \"$program\"",
    "cat <<E > out.py\n{}\nE",
    _CLIENT,
]


def _edited(old: str, new: str, root: Path) -> tuple[Decision, str]:
    (root / "tool.sh").write_text(f"#!/bin/bash\n{old}\n")
    handler = SecretFileGuardHandler()
    line = new.splitlines()
    before = old.splitlines()
    changed = next(index for index, text in enumerate(line) if text != before[index])
    hook_input = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(root / "tool.sh"),
            "old_string": before[changed],
            "new_string": line[changed],
        },
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("form", _FORMS)
def test_a_product_is_allowed_in_a_script(top_level: Path, form: str, line: str) -> None:
    decision, said = _wrote(f"#!/bin/bash\n{form.format(line)}\n", top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("form", _FORMS)
def test_a_product_is_allowed_in_a_command(top_level: Path, form: str) -> None:
    decision, said = _said(form.format(_LINES[0]), top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("form", _FORMS)
def test_one_line_may_be_edited_into_a_product(top_level: Path, form: str) -> None:
    program = "count = 2\nsize = 3\ntotal = {}\nprint(total)"
    decision, said = _edited(
        form.format(program.format("0")), form.format(program.format("count * size")), top_level
    )
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize(
    "command",
    [
        "bash <<'E'\ncat *\nE",
        "bash <<'E'\ntotal = 1\ncat * notes\nE",
        "bash -c 'cat * notes'",
        "bash -c 'total = 2 * 3; cat * notes'",
        "bash -c 'cat -n * notes'",
        "p='cat * notes'\nbash -c \"$p\"",
        "bash -c 'cat = * notes'",
        "bash <<'E'\ncat = notes, * other\nE",
        "S=bash\n$S <<'E'\ncat * notes\nE",
        "run() { bash; }\nrun <<'E'\ncat * notes\nE",
        "python3 - <<PY\nx = '$(cat *)'\nPY",
        "python3 - <<PY\nx = 2 * 3\ny = `cat *`\nPY",
        "python3 -c \"x = '$(cat *)'\"",
        "python3 -c 'x = 2 * 3'; cat *",
        "out=\"$(python3 -c 'x = 2 * 3'; cat *)\"",
        "echo 'a'\ncat * notes\necho 'b'",
        "printf '* diff=x' > .gitattributes; git diff",
    ],
)
def test_what_a_shell_expands_stays_refused(top_level: Path, command: str) -> None:
    assert _wrote(f"#!/bin/bash\n{command}\n", top_level)[0] is Decision.DENY
