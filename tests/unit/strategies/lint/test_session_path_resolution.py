"""Lint tool resolution finds a tool wherever the session's own shell does (GitHub #825).

The daemon may have been started by a process whose PATH lacks the directories
the SESSION's PATH holds (an upgrade restart, a service manager), so a tool the
session finds with ``command -v`` was reported "not found" and edit-time lint
was silently off. The resolver now also searches the session's PATH (stamped on
the payload by the daemon from the connected hook process) and the standard
per-user tool directories, and can name every directory it searched.
"""

import stat
from pathlib import Path

import pytest

from claude_code_hooks_daemon.strategies.lint.common import (
    INTERPRETER_BIN_DIR,
    lint_search_dirs,
    resolve_lint_executable,
)

TOOL = "n825-tool"


def _make_tool(directory: Path, name: str = TOOL) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / name
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return tool


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A daemon PATH that holds nothing, and a fake HOME; returns the HOME."""
    daemon_path = tmp_path / "daemon-path"
    daemon_path.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", str(daemon_path))
    monkeypatch.setenv("HOME", str(home))
    return home


class TestSessionPath:
    def test_tool_only_on_the_session_path_is_found(self, tmp_path: Path, isolated: Path) -> None:
        tool = _make_tool(tmp_path / "session-bin")
        assert resolve_lint_executable(TOOL, (), str(tool.parent)) == str(tool)

    def test_tool_is_not_found_without_the_session_path(
        self, tmp_path: Path, isolated: Path
    ) -> None:
        _make_tool(tmp_path / "session-bin")
        assert resolve_lint_executable(TOOL, ()) is None

    def test_relative_and_empty_entries_are_ignored(
        self, tmp_path: Path, isolated: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cwd = tmp_path / "cwd"
        _make_tool(cwd)
        _make_tool(cwd / "rel")
        monkeypatch.chdir(cwd)
        session = f":rel:.:{tmp_path / 'nowhere'}"
        assert resolve_lint_executable(TOOL, (), session) is None
        assert all(directory.is_absolute() for directory in lint_search_dirs((), session))

    def test_workspace_bin_dir_wins_over_session_path(self, tmp_path: Path, isolated: Path) -> None:
        pinned = _make_tool(tmp_path / "ws" / "bin")
        session = _make_tool(tmp_path / "session-bin")
        assert resolve_lint_executable(TOOL, (pinned.parent,), str(session.parent)) == str(pinned)

    def test_daemon_path_wins_over_session_path(
        self, tmp_path: Path, isolated: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        daemon = _make_tool(tmp_path / "daemon-bin")
        session = _make_tool(tmp_path / "session-bin")
        monkeypatch.setenv("PATH", str(daemon.parent))
        assert resolve_lint_executable(TOOL, (), str(session.parent)) == str(daemon)

    def test_a_non_executable_file_is_not_a_tool(self, tmp_path: Path, isolated: Path) -> None:
        plain = tmp_path / "session-bin" / TOOL
        plain.parent.mkdir()
        plain.write_text("not executable")
        assert resolve_lint_executable(TOOL, (), str(plain.parent)) is None


class TestUserToolDirectories:
    def test_tool_in_home_local_bin_is_found(self, isolated: Path) -> None:
        tool = _make_tool(isolated / ".local" / "bin")
        assert resolve_lint_executable(TOOL, ()) == str(tool)

    def test_session_path_wins_over_home_dirs(self, tmp_path: Path, isolated: Path) -> None:
        _make_tool(isolated / ".local" / "bin")
        session = _make_tool(tmp_path / "session-bin")
        assert resolve_lint_executable(TOOL, (), str(session.parent)) == str(session)

    def test_only_existing_home_dirs_are_listed(self, isolated: Path) -> None:
        assert not any(
            str(directory).startswith(str(isolated)) for directory in lint_search_dirs(())
        )
        (isolated / ".local" / "bin").mkdir(parents=True)
        assert isolated / ".local" / "bin" in lint_search_dirs(())


class TestSearchedDirectories:
    def test_dirs_are_listed_in_search_order(self, tmp_path: Path, isolated: Path) -> None:
        workspace = tmp_path / "ws" / "bin"
        session = tmp_path / "session-bin"
        (isolated / ".local" / "bin").mkdir(parents=True)
        dirs = lint_search_dirs((workspace,), str(session))
        assert dirs == (
            workspace,
            INTERPRETER_BIN_DIR,
            tmp_path / "daemon-path",
            session,
            isolated / ".local" / "bin",
        )

    def test_duplicates_are_listed_once(self, tmp_path: Path, isolated: Path) -> None:
        session = str(tmp_path / "daemon-path")
        dirs = lint_search_dirs((), session)
        assert dirs.count(tmp_path / "daemon-path") == 1
