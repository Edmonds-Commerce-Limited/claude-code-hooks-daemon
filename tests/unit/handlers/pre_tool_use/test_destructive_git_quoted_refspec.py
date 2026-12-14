"""A quoted push refspec that deletes a remote branch is judged like an unquoted one."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
    _remote_delete_note,
    names_a_deletion,
)

_CONFIG = BranchesConfig()

_DELETING = [
    "git push origin :x",
    "git push origin ':x'",
    'git push origin ":x"',
    "git push origin '+:x'",
    'git push origin "+:x"',
    "git push origin +:x",
    "git push 'origin' ':x'",
    "git push origin ':refs/heads/x'",
    "git push origin --delete 'x'",
]


@pytest.mark.parametrize("command", _DELETING)
def test_the_remote_delete_note_names_the_branch(command: str, tmp_path: Path) -> None:
    note = _remote_delete_note(command, tmp_path, _CONFIG)
    assert note is not None
    assert "`x`" in note
    assert "delete-branch --remote-only x" in note


@pytest.mark.parametrize("command", _DELETING)
def test_the_command_counts_as_a_deletion(command: str) -> None:
    assert names_a_deletion(command) is True


@pytest.mark.parametrize("command", _DELETING)
def test_the_handler_refuses_it(command: str, tmp_path: Path) -> None:
    handler = DestructiveGitHandler()
    hook = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    assert handler.matches(hook) is True


@pytest.mark.parametrize(
    "command",
    ["git push origin 'main:main'", "git push origin 'x'", "git push origin HEAD:x"],
)
def test_a_push_with_a_source_is_not_a_delete(command: str, tmp_path: Path) -> None:
    assert names_a_deletion(command) is False
