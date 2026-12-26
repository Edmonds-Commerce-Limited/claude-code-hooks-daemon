"""A new session is told when the config is ahead of the release it pins (Plan 00645)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.session_start.version_check import VersionCheckHandler

_MODULE = "claude_code_hooks_daemon.handlers.session_start.version_check"
_AHEAD = 'daemon:\n  expected_version: "3.73.1"\nbranches:\n  home: main\n'


def _said(tmp_path: Path, text: str | None, *, self_install: bool = False) -> str:
    config = tmp_path / "hooks-daemon.yaml"
    if text is not None:
        config.write_text(text)
    hook_input: dict[str, Any] = {
        "hook_event_name": "SessionStart",
        "session_id": "s",
        "transcript_path": str(tmp_path / "none.jsonl"),
        "cwd": str(tmp_path),
    }
    with (
        patch(f"{_MODULE}.ProjectContext.config_path", return_value=config),
        patch(f"{_MODULE}.ProjectContext.config_dir", return_value=tmp_path),
        patch(f"{_MODULE}.ProjectContext.self_install_mode", return_value=self_install),
        patch(f"{_MODULE}.ProjectContext.daemon_untracked_dir", return_value=tmp_path),
        patch(f"{_MODULE}.read_install_stamp", return_value=None),
        patch(f"{_MODULE}.__version__", "3.73.1"),
        patch.object(VersionCheckHandler, "_get_latest_version", return_value=None),
    ):
        handler = VersionCheckHandler()
        assert handler.matches(hook_input)
        result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    return "\n".join(result.context)


def test_a_config_ahead_is_named(tmp_path: Path) -> None:
    said = _said(tmp_path, _AHEAD)
    assert "branches.home" in said
    assert "3.73.1" in said


@pytest.mark.parametrize(
    "text",
    ['daemon:\n  expected_version: "3.73.1"\n', "daemon: {}\nbranches: {home: main}\n", "a: ["],
)
def test_nothing_is_said_otherwise(tmp_path: Path, text: str) -> None:
    assert _said(tmp_path, text) == ""


def test_the_daemons_own_repository_is_not_judged(tmp_path: Path) -> None:
    assert _said(tmp_path, _AHEAD, self_install=True) == ""


def test_a_config_that_is_gone_says_nothing(tmp_path: Path) -> None:
    assert _said(tmp_path, None) == ""


def test_it_is_said_beside_the_notice_about_another_version(tmp_path: Path) -> None:
    """The pin names another version than the one running: both are said."""
    text = _AHEAD.replace("3.73.1", "3.73.0")
    said = _said(tmp_path, text)
    assert "VERSION DRIFT" in said
    assert "branches.home" in said
