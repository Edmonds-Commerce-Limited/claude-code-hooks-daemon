"""The quoted command of ``ssh`` is judged as the command it is on the host (GitHub #842)."""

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

_ONLY_TEXT = [
    "ssh host 'python3 -c \"print(100*(d[1]))\"'",
    "ssh -p 22 me@host 'python3 -c \"print(100*(d[1]))\"'",
    "timeout 20 ssh host 'python3 -c \"print(100*(d[1]))\"'",
    "ssh host 'cd app && python3 -c \"print(100*(d[1]))\"'",
]

_OPENS_A_PROTECTED_FILE = [
    f"ssh host 'cat {_NAME}'",
    "ssh host 'cat dem*'",
    "ssh host 'python3 -c \"print(100*(d[1]))\"; cat dem*'",
    f'ssh host \'python3 -c "print(100*(d[1])); open(\\"{_NAME}\\")"\'',
    f"ssh -F {_NAME} host 'python3 -c \"print(100*(d[1]))\"'",
    f"ssh -i {_NAME} host 'uptime'",
    f"ssh host 'python3 -c \"print(100*(d[1]))\"' && cat {_NAME}",
    f"ssh host 'bash -c \"cat {_NAME}\"'",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with a protected file at its root, whose content says it is encrypted."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _NAME).write_bytes(b"$ANSIBLE_VAULT;1.1;AES256\n6162\n")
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


def test_a_warning_about_the_remote_text_is_kept(project: Path) -> None:
    remote = 'python3 -c "print(100*(d[1]))"; d=$(mktemp -d); cd "$d" && grep -rn foo .'
    for command in (remote, f"ssh host '{remote}'"):
        handler = SecretFileGuardHandler()
        event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
        assert handler.matches(event), command
        result = handler.handle(event)
        assert result.decision is Decision.ALLOW
        assert result.context or result.reason


@pytest.mark.parametrize("command", _ONLY_TEXT)
def test_a_product_in_the_remote_text_is_allowed(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.ALLOW


@pytest.mark.parametrize("command", _OPENS_A_PROTECTED_FILE)
def test_a_protected_name_on_either_side_is_denied(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.DENY
