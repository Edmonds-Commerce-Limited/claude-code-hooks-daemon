"""An added piece of a script may start behind an odd apostrophe (GitHub #1172).

What is quoted there and what is not are then the wrong way round, and lines join into one word.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler

_LINE = (
    """grep -q '^a: 1$' "${records[0]}" || fail "run's trace: $(tr '\\n' '|' <"${records[0]}")"\n"""
)
_CALL = """secrets_masked "${records[0]}" || fail "run's words: $(cat "${records[0]}")"\n"""
_FILL = """  records=("$STATE"/*/run.txt)\n"""


def _refused(project: Path, added: str) -> bool:
    script = project / "suite.bash"
    script.write_text("true\n")
    event = {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(script), "old_string": "absent", "new_string": added},
        "cwd": str(project),
    }
    handler = SecretFileGuardHandler()
    return handler.matches(event) and handler.handle(event).decision is Decision.DENY


@pytest.mark.parametrize(
    "added",
    [
        f"y's folder.\n{_LINE}{_CALL}# in the run directory's folder\n{_FILL}",
        f"it's\n{_CALL}{_FILL}",
        f"{_LINE}{_CALL}{_FILL}",
        f"# the directory's state\n{_FILL}{_LINE}{_CALL}",
    ],
)
def test_lines_that_only_name_a_function_are_allowed(project: Path, added: str) -> None:
    assert not _refused(project, added)


@pytest.mark.parametrize(
    "added",
    [
        "x='[ly]*'\ncat $x\n",
        f"{_LINE}x='[ly]*'\ncat $x\n",
        "x='a\n[ly]*'\ncat $x\n",
        "cat [ly]*\n",
    ],
)
def test_a_pattern_that_opens_a_protected_file_is_refused(project: Path, added: str) -> None:
    assert _refused(project, added)
