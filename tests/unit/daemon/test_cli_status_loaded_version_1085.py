"""``status`` names the version the running daemon loaded (GitHub #1085).

A daemon started before an upgrade goes on serving the old code, and every line of
``status`` looked healthy. The version comes from the daemon's own answer.
"""

import argparse
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from tests.unit.daemon.test_cli_status_install_stamp import (
    _make_project,
    mock_git_checks,
    reset_project_context,
)

from claude_code_hooks_daemon.daemon.cli import cmd_status
from claude_code_hooks_daemon.daemon.config import DaemonConfig
from claude_code_hooks_daemon.daemon.server import HooksDaemon
from claude_code_hooks_daemon.version import __version__

__all__ = ["mock_git_checks", "reset_project_context"]


def _status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], health: dict[str, Any] | None
) -> tuple[int, list[str]]:
    socket_path = _make_project(tmp_path)
    cli = "claude_code_hooks_daemon.daemon.cli"
    with (
        patch(f"{cli}.read_pid_file", return_value=12345),
        patch(f"{cli}.get_socket_path", return_value=socket_path),
        patch(f"{cli}._query_daemon_health", return_value=health),
    ):
        code = cmd_status(argparse.Namespace(project_root=tmp_path))
    lines = capsys.readouterr().out.splitlines()
    return code, [line for line in lines if line.startswith(("Version:", "WARNING: the "))]


def test_the_same_version_is_named_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines = _status(tmp_path, capsys, {"status": "healthy", "version": __version__})
    assert (code, lines) == (0, [f"Version: v{__version__}"])


def test_another_version_is_a_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines = _status(tmp_path, capsys, {"status": "healthy", "version": "1.2.3"})
    (line,) = lines
    assert code == 0
    assert line.startswith("WARNING: the running daemon has loaded version v1.2.3, but ")
    assert f"v{__version__} is installed" in line
    assert "restart" in line


@pytest.mark.parametrize("health", [None, {"status": "healthy"}])
def test_an_unknown_version_is_said(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], health: dict[str, Any] | None
) -> None:
    code, lines = _status(tmp_path, capsys, health)
    (line,) = lines
    assert code == 0
    assert line.startswith("WARNING: the version the running daemon has loaded is unknown")
    assert f"v{__version__} is installed" in line


def test_the_daemon_answers_with_its_own_version(tmp_path: Path) -> None:
    config = DaemonConfig(socket_path=tmp_path / "d.sock", pid_file_path=tmp_path / "d.pid")
    daemon = HooksDaemon(config=config, controller=MagicMock(spec=[]))
    response = daemon._handle_system_request({"action": "health"}, None)
    assert response["result"]["version"] == __version__
