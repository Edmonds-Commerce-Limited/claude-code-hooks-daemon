"""Both lint gates find a tool on the SESSION's PATH, and say where they looked (GitHub #825)."""

from __future__ import annotations

import stat
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import (
    StagedLintGateHandler,
)

TOOL = "n825-gate-tool"
_RUN = "claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit.subprocess.run"


def _make_tool(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / TOOL
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return tool


@pytest.fixture(autouse=True)
def _daemon_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "daemon-path").mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "daemon-path"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


class TestLintOnEdit:
    def test_tool_on_the_session_path_is_found_and_run(self, tmp_path: Path) -> None:
        tool = _make_tool(tmp_path / "session-bin")
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")
        hook_input = {HookInputField.SESSION_PATH: str(tool.parent)}
        completed = subprocess.CompletedProcess([], 0, "", "")

        with patch(_RUN, return_value=completed) as run:
            result = LintOnEditHandler()._run_lint_command(
                hook_input, f"{TOOL} {{file}}", str(target), "Python"
            )

        assert result is None
        assert run.call_args.args[0][0] == str(tool)

    def test_tool_in_the_home_local_bin_is_found(self, tmp_path: Path) -> None:
        tool = _make_tool(tmp_path / "home" / ".local" / "bin")
        assert LintOnEditHandler()._resolve_executable(TOOL, (), None) == str(tool)

    def test_not_found_message_names_the_searched_directories_in_order(
        self, tmp_path: Path
    ) -> None:
        session_bin = tmp_path / "session-bin"
        session_bin.mkdir()
        local_bin = tmp_path / "home" / ".local" / "bin"
        local_bin.mkdir(parents=True)
        hook_input = {HookInputField.SESSION_PATH: str(session_bin)}

        result = LintOnEditHandler()._run_lint_command(
            hook_input, f"{TOOL} {{file}}", str(tmp_path / "x.py"), "Python"
        )

        assert result is not None
        assert result.decision == Decision.ALLOW
        message = " ".join(result.context)
        assert "lint tool not found" in message
        positions = [
            message.index(str(directory))
            for directory in (tmp_path / "daemon-path", session_bin, local_bin)
        ]
        assert positions == sorted(positions)


class TestStagedLintGate:
    def test_tool_on_the_session_path_is_found(self, tmp_path: Path) -> None:
        tool = _make_tool(tmp_path / "session-bin")
        resolved = StagedLintGateHandler()._resolve_executable(TOOL, (), str(tool.parent))
        assert resolved == str(tool)

    def test_tool_in_the_home_local_bin_is_found(self, tmp_path: Path) -> None:
        tool = _make_tool(tmp_path / "home" / ".local" / "bin")
        assert StagedLintGateHandler()._resolve_executable(TOOL, (), None) == str(tool)

    def test_workspace_bin_still_wins_over_the_session_path(self, tmp_path: Path) -> None:
        pinned = _make_tool(tmp_path / "ws" / "bin")
        session = _make_tool(tmp_path / "session-bin")
        resolved = StagedLintGateHandler()._resolve_executable(
            TOOL, (pinned.parent,), str(session.parent)
        )
        assert resolved == str(pinned)
