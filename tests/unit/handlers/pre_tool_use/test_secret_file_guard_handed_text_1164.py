"""A command handed to a script or to Ansible as one quoted text is read by its own quotes (#1164)."""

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
    "bash run.sh 'grep \"<[a-z]*>\"'",
    "bash run.sh 'grep \"([a-z]*)\"'",
    "bash run.sh 'grep \"a|[a-z]*\"'",
    "bash run.sh 'grep \"a [a-z]*\"'",
    "bash run.sh \"grep '<[a-z]*>'\"",
    "bash -x run.sh 'grep \"<[a-z]*>\"'",
    "./run.sh 'grep \"<[a-z]*>\"'",
    "timeout 20 scripts/remote.bash host1 'help set | grep -E \"demo.*|size\"'",
    "ansible h -m shell -a 'x | grep -o \"<[a-z]*>\" | sort'",
    "ansible h -b -a 'grep -o \"<[a-z]*>\" notes.txt'",
    "ansible h -m ansible.builtin.shell -a 'x | grep -o \"<[a-z]*>\"'",
    "ansible h -m ansible.legacy.command -a 'grep -o \"<[a-z]*>\" notes.txt'",
    "ansible h -bm shell -a 'x | grep -o \"<[a-z]*>\"'",
    "sub/ans h -m shell -a 'x | grep -o \"<[a-z]*>\"'",
    "./run.bash h -m shell -a \"grep -o 'mbps_wr=<[a-z]*>' o.log\" 2>&1",
    "./run.bash h -m shell -a \"grep -o 'mbps_wr=<[a-z]*>' o.log\" | cat",
    "./run.bash h -m shell -a \"grep -o 'mbps_wr=<[a-z]*>' o.log\" -b",
    "./run.bash h -m shell -a \"grep -o '<[a-z]*>' o.log\" > out.txt 2>&1; python3 read.py out.txt",
    "cd sub && ansible h -m shell -a 'grep \"<[a-z]*>\" o.log' 2>&1 | sort | head -n 3",
    "ssh one 'grep \"<[a-z]*>\" o.log' 2>&1; ssh two 'grep \"<[a-z]*>\" o.log' 2>&1",
]

_REACHES_A_PROTECTED_FILE = [
    "bash run.sh 'grep -o x [a-z]*'",
    "bash run.sh 'grep \"<x>\" [a-z]*'",
    "bash run.sh 'grep \"<[a-z]*>\"; cat dem*'",
    f"bash run.sh 'grep \"<[a-z]*>\" {_NAME}'",
    f"bash run.sh {_NAME} 'grep \"<[a-z]*>\"'",
    "bash run.sh dem* 'grep \"<[a-z]*>\"'",
    "bash run.sh 'bash -c \"cat dem*\"'",
    'bash run.sh \'python3 -c "import glob; print(glob.glob(\\"dem*\\"))"\'',
    f"bash run.sh 'grep \"<[a-z]*>\"' && cat {_NAME}",
    "ansible h -m shell -a 'x | grep -o \"<[a-z]*>\" [a-z]*'",
    "ansible h -m shell -a 'x | grep -o \"<[a-z]*>\"; x | cat dem*'",
    f"ansible -i {_NAME} h -m shell -a 'grep \"<[a-z]*>\"'",
    "ansible h -m ansible.builtin.shell -a 'x | cat dem*'",
    "sub/ans h -m shell -a 'x | grep -o \"<[a-z]*>\" [a-z]*'",
    "bash run.sh 'grep \"<[a-z]*>\"' 2>&1; cat dem*",
    "bash run.sh 'grep \"<[a-z]*>\"' | cat dem*",
    "bash run.sh 'grep \"<[a-z]*>\" [a-z]*' 2>&1 | cat",
    f"bash run.sh 'grep \"<[a-z]*>\"' 2>&1 | cat - {_NAME}",
    f"ansible h -m shell -a 'grep \"<[a-z]*>\"' -i {_NAME}",
    "ssh one 'grep \"<[a-z]*>\" o.log' 2>&1; ssh two 'cat dem*' 2>&1",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with one protected file at its root."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _NAME).write_bytes(b"not-a-real-one\n")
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


@pytest.mark.parametrize("command", _ONLY_TEXT)
def test_a_pattern_in_inner_quotes_is_text(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.ALLOW


@pytest.mark.parametrize("command", _REACHES_A_PROTECTED_FILE)
def test_what_reaches_a_protected_file_is_denied(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.DENY
