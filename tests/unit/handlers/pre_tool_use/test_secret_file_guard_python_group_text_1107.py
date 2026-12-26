"""A group in a Python regular expression is not a bash extended glob (GitHub #1107).

``^[^#]*(?:a|b)`` holds ``*(``, which opens one of bash's groups, so with a protected file or a
link to one in the project the text was named as the file. Bash hands the program on as
written. A program that runs, expands or writes its text, and text a shell reads, stay refused.
Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_PATTERN = 'import re\nprint(re.compile(r"^[^#]*(?:a|b)").search("x"))'

KEPT = {
    "a-heredoc": f"python3 - <<'EOF'\n{_PATTERN}\nEOF\n",
    "a-program-word": f"python3 -c '{_PATTERN}'\n",
    "a-product-beside-it": f"python3 - <<'EOF'\n{_PATTERN}\nn = 2*(3+4)\nEOF\n",
}

#: Something may read the text as a shell does.
EXPANDED = {
    "a-group-as-an-operand": "shopt -s extglob; cat !(x)\n",
    "a-program-that-runs-it": (
        "python3 - <<'EOF'\nimport os\nos.popen(\"shopt -s extglob; cat !(x)\")\nEOF\n"
    ),
    "a-program-piped-to-a-shell": "python3 -c 'print(\"cat !(x)\")' | bash -O extglob\n",
    "a-heredoc-a-shell-reads": "bash -O extglob <<'EOF'\ncat !(x)\nEOF\n",
    "a-group-beside-the-program": f"python3 - <<'EOF' && cat !(x)\n{_PATTERN}\nEOF\n",
}

_BOLD = """from pathlib import Path
path = Path("{}")
text = path.read_text(encoding="utf-8")
text = text.replace("a", "**`b`** x")
text = text.replace("c", "**`f`**(b) and !(b)")
path.write_text(text, encoding="utf-8")
"""
_INTO_A_NOTE = f"python3 -I - <<'EOF' && grep -n 'one' n.md\n{_BOLD.format('n.md')}EOF\n"
KEPT_IN_A_COMMAND = {
    "written-into-a-note": _INTO_A_NOTE,
    "written-by-a-program-word": f"python3 -c '{_BOLD.format('n.md')}' && wc -l n.md",
}
EXPANDED |= {
    "written-into-a-script": _INTO_A_NOTE.replace("n.md", "n.sh"),
    "written-into-a-note-that-is-run": f"{_INTO_A_NOTE}bash -O extglob n.md\n",
}


@pytest.mark.parametrize("name", KEPT_IN_A_COMMAND)
def test_a_group_written_into_a_note_names_no_file(project: Path, name: str) -> None:
    assert _bash(project, KEPT_IN_A_COMMAND[name]) is Decision.ALLOW


@pytest.mark.parametrize("name", KEPT)
def test_a_regular_expression_names_no_file(project: Path, name: str) -> None:
    assert _bash(project, KEPT[name]) is Decision.ALLOW


@pytest.mark.parametrize("name", KEPT)
def test_a_script_holding_one_names_no_file(project: Path, name: str) -> None:
    assert _write(project, KEPT[name]) is Decision.ALLOW


@pytest.mark.parametrize("name", EXPANDED)
def test_a_group_a_shell_may_read_stays_refused(project: Path, name: str) -> None:
    assert _bash(project, EXPANDED[name]) is Decision.DENY
