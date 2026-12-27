"""A type name with empty braces that a command only prints is no file (GitHub #1212)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"

PRINTED = [
    "awk '{ print } /^type/ { print \"var _ = zztokField{}\" }' a.go > b.go",
    "awk -v row='zztokField{}' '{ print row }' a.go > b.go",
    "printf '%s\\n' 'zztokField{}' >> a.go",
]
READ = [
    "awk '{ print }' 'zztokField{}'",
    "awk '{ print }' zztokField.txt",
    "awk 'BEGIN { while ((getline line < \"zztokField{}\") > 0) print line }'",
    "awk '{ print > \"zztokField{}\" }' a.go",
    "awk '{ print \"zztokField{}\" }' zztokField.txt > b.go",
]


def _is_denied(folder: Path, tool: str, **tool_input: str) -> bool:
    handler = SecretFileGuardHandler()
    handler._protected_paths = ["*zztok*"]
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(folder),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize("command", PRINTED)
def test_a_printed_type_name_is_allowed(tmp_path: Path, command: str) -> None:
    script = tmp_path / "a.sh"
    assert not _is_denied(tmp_path, "Bash", command=command)
    assert not _is_denied(
        tmp_path, "Write", file_path=str(script), content=f"{_SHEBANG}{command}\n"
    )
    script.write_text(f"{_SHEBANG}echo one\n")
    assert not _is_denied(
        tmp_path, "Edit", file_path=str(script), old_string="echo one", new_string=command
    )


@pytest.mark.parametrize("command", READ)
def test_a_name_that_a_command_opens_stays_refused(tmp_path: Path, command: str) -> None:
    script = tmp_path / "a.sh"
    assert _is_denied(tmp_path, "Bash", command=command)
    assert _is_denied(tmp_path, "Write", file_path=str(script), content=f"{_SHEBANG}{command}\n")


def test_a_line_added_inside_the_awk_program_is_read_in_the_file(tmp_path: Path) -> None:
    script = tmp_path / "a.sh"
    script.write_text(f"{_SHEBANG}awk '\n  {{ print }}\n' a.go > b.go\n")
    old = "  { print }\n"
    added = f'{old}  END {{ print "zztokField{{}}" }}\n'
    assert not _is_denied(tmp_path, "Edit", file_path=str(script), old_string=old, new_string=added)
