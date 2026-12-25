"""A write into the session's own scratch directory passes a session-id pattern (GitHub #1141).

The daemon names that directory after the session and tells the session to write there, so its
name is no text the author chose. Only that one name is left out of the path check: another
session's directory, a file name and the written text are judged as before.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.scratch_ttl import session_dir
from claude_code_hooks_daemon.handlers.pre_tool_use import sensitive_content as module
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)

_SESSION = "probeid-1111-aaaa"
_OTHER = "probeid-2222-bbbb"
_PATTERN = {"name": "session-id", "pattern": "probeid-[0-9]+-[a-z]+", "description": "d"}
_NOW = 1_798_000_000.0


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    reset_data_layer()
    monkeypatch.setattr(module, "resolve_project_root", lambda: str(tmp_path))
    yield tmp_path
    reset_data_layer()


def _decision(
    path: Path, text: str = "harmless\n", tool: str = "Write", session: str | None = _SESSION
) -> Decision:
    handler = SensitiveContentHandler()
    handler._public_patterns = [_PATTERN]
    field = "content" if tool == "Write" else "new_string"
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": {"file_path": str(path), field: text},
        "session_id": session,
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _scratch(project: Path, session: str = _SESSION) -> Path:
    return session_dir(project / "untracked" / "scratch", session, now=_NOW)


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("name", ["note.txt", "deep/er/note.txt"])
def test_a_write_into_the_sessions_own_directory_is_allowed(
    project: Path, tool: str, name: str
) -> None:
    assert _decision(_scratch(project) / name, tool=tool) == Decision.ALLOW


def test_another_sessions_directory_is_judged(project: Path) -> None:
    assert _decision(_scratch(project, _OTHER) / "note.txt") == Decision.DENY


def test_a_call_without_a_session_id_is_judged(project: Path) -> None:
    assert _decision(_scratch(project) / "note.txt", session=None) == Decision.DENY


def test_the_id_in_a_file_name_is_judged(project: Path) -> None:
    assert _decision(_scratch(project) / f"{_SESSION}.txt") == Decision.DENY


def test_the_id_in_the_text_is_judged(project: Path) -> None:
    assert _decision(_scratch(project) / "note.txt", f"id {_SESSION}\n") == Decision.DENY


@pytest.mark.parametrize(
    "folder",
    [
        "docs/{name}",
        "untracked/{name}",
        "untracked/scratch/ttl-24h/x/{name}",
        "untracked/scratch/ttl-24h/{session}",
        "untracked/scratch/ttl-24h/{name}-more",
    ],
)
def test_the_same_name_in_another_place_is_judged(project: Path, folder: str) -> None:
    name = _scratch(project).name
    path = project / folder.format(name=name, session=_SESSION) / "note.txt"

    assert _decision(path) == Decision.DENY
