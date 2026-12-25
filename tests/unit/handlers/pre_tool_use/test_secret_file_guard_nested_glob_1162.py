"""A pattern a second shell expands is judged beside its own quoted spelling (GitHub #1162)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_NAME = "demo." + "sec" + "ret"

_EXPANDED = [
    "grep 'demo.*' x; cat demo.*",
    'bash -c "cat demo.*"',
    "bash -c \"grep 'demo.*' x; cat demo.*\"",
    "grep 'demo.*' x; bash -c \"cat demo.*\"",
    "grep \"demo.*\" x; bash -c 'cat demo.*'",
    "bash -c \"echo 'demo.*'; cat demo.*\"",
    "eval \"grep 'demo.*' x; cat demo.*\"",
    "ssh host \"grep 'demo.*' x; cat demo.*\"",
    "bash -c 'grep \"demo.*\" x; cat demo.*'",
    'bash -c "grep \\"demo.*\\" x; cat demo.*"',
    "bash -c \"grep 'demo.*' x; cat<demo.*\"",
    "grep 'demo.*' x; bash -c \"sh -c 'cat demo.*'\"",
]

_NOT_EXPANDED = [
    "bash -c \"grep 'demo.*' x\"",
    "bash -c 'grep \"demo.*\" x'",
    "ssh host \"grep 'demo.*' x | sort\"",
    "grep 'demo.*' x; bash -c 'echo done'",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with a protected file at its root."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _NAME).write_bytes(b"not-a-real-secret\n")
    (root / "x").write_bytes(b"x\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


@pytest.mark.parametrize("command", _EXPANDED)
def test_an_unquoted_pattern_in_a_program_is_denied(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.DENY


@pytest.mark.parametrize("command", _NOT_EXPANDED)
def test_a_pattern_quoted_for_the_second_shell_is_allowed(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.ALLOW
