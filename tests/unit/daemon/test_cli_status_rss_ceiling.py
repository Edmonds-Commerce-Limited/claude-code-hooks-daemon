"""``status`` shows the RSS ceiling and the last recycle with or without a daemon (Plan 00648 Task 3.1).

A recycled daemon is, until the next hook call, a daemon that is not running:
that is exactly when an operator asks what happened.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import cmd_status
from claude_code_hooks_daemon.daemon.rss_ceiling import RecycleRecord, write_recycle_record

RECORD = RecycleRecord(rss_mib=901, ceiling_mib=512, recycled_at="2026-12-05T10:00:00Z")


@pytest.fixture(autouse=True)
def mock_git_checks(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.project_context.ProjectContext._get_git_repo_name",
        lambda project_root: "test-repo",
    )
    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.project_context.ProjectContext._get_git_toplevel",
        lambda project_root: project_root,
    )


@pytest.fixture(autouse=True)
def reset_project_context() -> None:
    ProjectContext._initialized = False


def _status(tmp_path: Path, *, running: bool, capsys: Any) -> tuple[int, str]:
    untracked = tmp_path / ".claude" / "hooks-daemon" / "untracked"
    (untracked / "venv").mkdir(parents=True)
    socket_path = untracked / "venv" / "socket"
    socket_path.touch()
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '1.0'\ndaemon:\n  memory:\n    rss_ceiling_mib: 512\n"
    )
    write_recycle_record(untracked, RECORD)
    with (
        patch.object(cli, "read_pid_file", return_value=12345 if running else None),
        patch.object(cli, "get_socket_path", return_value=socket_path),
        patch.object(cli, "_daemon_untracked_dir", return_value=untracked),
    ):
        rc = cmd_status(argparse.Namespace(project_root=tmp_path))
    return rc, capsys.readouterr().out


def test_a_running_daemon_shows_the_ceiling_and_the_last_recycle(
    tmp_path: Path, capsys: Any
) -> None:
    rc, out = _status(tmp_path, running=True, capsys=capsys)
    assert rc == 0
    assert "RSS ceiling: 512 MiB" in out
    assert "Last RSS recycle: 2026-12-05T10:00:00Z at 901 MiB (ceiling 512 MiB)" in out


def test_no_daemon_still_shows_the_ceiling_and_the_last_recycle(
    tmp_path: Path, capsys: Any
) -> None:
    rc, out = _status(tmp_path, running=False, capsys=capsys)
    assert rc == 1
    assert "Daemon: NOT RUNNING" in out
    assert "RSS ceiling: 512 MiB" in out
    assert "Last RSS recycle: 2026-12-05T10:00:00Z at 901 MiB (ceiling 512 MiB)" in out
