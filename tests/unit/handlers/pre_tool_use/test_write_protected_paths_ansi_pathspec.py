"""Operand shapes write_protected_paths must read: ANSI-C quoting, git pathspecs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options

LISTED = [".env.local", ".env.*.local"]


def _handler(root: Path) -> WriteProtectedPathsHandler:
    handler = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(handler, {"paths": LISTED})
    return handler


def _bash(root: Path, command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}


@pytest.mark.parametrize(
    "command",
    [
        "foo $'.env.x.local'",
        "foo $'.env.x\\x2elocal'",
        "foo $'\\x2eenv.x.local'",
        "git checkout HEAD -- '*.local'",
        "git checkout HEAD~1 -- .env.x.local",
        "git checkout -- ':(glob).env.*.local'",
        "git checkout -- ':(top).env.x.local'",
        "git checkout -- ':/.env.x.local'",
        "git restore --source=HEAD -- ':(glob,top).env.*.local'",
        "git checkout main -- ':!docs' '*.local'",
    ],
)
def test_the_shape_is_denied(tmp_path: Path, command: str) -> None:
    assert _handler(tmp_path).matches(_bash(tmp_path, command)) is True


@pytest.mark.parametrize(
    "command",
    [
        "foo $'harmless.txt'",
        "git checkout HEAD -- README.md",
        "git checkout -- ':(glob)docs/*.md'",
        "git checkout main",
    ],
)
def test_an_unrelated_shape_is_allowed(tmp_path: Path, command: str) -> None:
    assert _handler(tmp_path).matches(_bash(tmp_path, command)) is False


def test_an_unresolvable_ansi_operand_that_could_name_a_listed_path_fails_closed(
    tmp_path: Path,
) -> None:
    assert _handler(tmp_path).matches(_bash(tmp_path, "foo $'\\x00.env.x.local'")) is True
