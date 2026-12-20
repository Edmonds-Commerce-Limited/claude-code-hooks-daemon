"""The enforcement-status probe searches what the edit-time gate searches, and says so (GitHub #825)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
from claude_code_hooks_daemon.strategies.lint import common


def test_the_message_names_the_real_search_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    daemon_bin = tmp_path / "daemon-path"
    interpreter_bin = tmp_path / "interp"
    daemon_bin.mkdir()
    interpreter_bin.mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("PATH", str(daemon_bin))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(common, "INTERPRETER_BIN_DIR", interpreter_bin)

    statuses = LintOnEditHandler().get_enforcement_status(tmp_path)

    assert statuses
    for status in statuses:
        assert str(daemon_bin) in status
        assert str(interpreter_bin) in status
        assert "session" in status
        assert "workspace bin dirs, interpreter bin, or PATH" not in status
