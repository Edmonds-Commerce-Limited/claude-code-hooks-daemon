"""write_protected_paths: the operands after a `$(...)` word are judged too (#982).

The shared tokenizer ends a command's words at the first word a command
substitution hides, so `rm $(echo x) kit/record.toml` was read as `rm` with no
operands and allowed. What follows such a word is judged by the protected file's name.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options


@pytest.fixture
def root(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "record.toml").write_text("x = 1\n")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "file").write_text("y\n")
    return tmp_path


@pytest.fixture
def guard(root: Path) -> WriteProtectedPathsHandler:
    handler = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(handler, {"paths": ["kit/record.toml"]})
    return handler


def _decision(guard: WriteProtectedPathsHandler, root: Path, command: str) -> str:
    event: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not guard.matches(event):
        return "allow"
    return guard.handle(event).decision.value


class TestProtectedOperandAfterSubstitutionIsDenied:
    """A substitution word is no cover for the operands after it."""

    @pytest.mark.parametrize(
        "command",
        [
            "rm $(echo x) kit/record.toml",
            "rm `echo x` kit/record.toml",
            "mv $(echo x) kit/record.toml",
            "rm -f $(echo x) other/file kit/record.toml",
            "make clean $(echo x) kit/record.toml",
            "make -kC work $(echo clean) ../kit/record.toml",
            "rm $(echo x) $(echo y) kit/record.toml",
            "rm \"$(echo x)\" kit/record.toml",
            "rm kit/record.toml",
            "echo ok && rm $(echo x) kit/record.toml",
        ],
    )
    def test_denied(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestOrdinarySubstitutionIsAllowed:
    """A substitution with no protected name after it is judged as before."""

    @pytest.mark.parametrize(
        "command",
        [
            "rm $(echo x) other/file",
            "make clean $(echo x) other/file",
            "rm `echo x` other/file",
            "mv $(echo x) other/file",
            "rm $(echo x)",
            "echo $(echo x) kit/record.toml",
            "cat $(echo x) kit/record.toml",
        ],
    )
    def test_allowed(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "allow"
