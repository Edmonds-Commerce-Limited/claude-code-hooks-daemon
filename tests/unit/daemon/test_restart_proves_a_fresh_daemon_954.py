"""A restart succeeds only with a daemon that started after it was asked for (GitHub #954).

``cmd_start`` reuses any live daemon and returns 0. Behind a stop that is right for one a hook
started meanwhile, and wrong for one that was there before the restart.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import psutil
import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.cli import cmd_restart
from claude_code_hooks_daemon.daemon.paths import PidRecord

_CLI = "claude_code_hooks_daemon.daemon.cli"


@pytest.fixture
def args(tmp_path: Path) -> argparse.Namespace:
    claude_dir = tmp_path / ".claude"
    (claude_dir / "hooks-daemon").mkdir(parents=True)
    (claude_dir / "hooks-daemon.yaml").write_text("version: '1.0'\n")
    for command in (
        ["git", "init", "-q", str(tmp_path)],
        ["git", "-C", str(tmp_path), "remote", "add", "origin", "https://example.test/a.git"],
    ):
        subprocess.run(command, check=True, timeout=Timeout.GIT_WORKTREE)
    return argparse.Namespace(project_root=tmp_path)


def _restart(
    args: argparse.Namespace,
    *,
    started: float | Exception,
    start_rc: int = 0,
    recorded: bool = True,
) -> int:
    """Restart with a daemon answering whose process began at ``started``."""
    process = MagicMock()
    if isinstance(started, Exception):
        process.create_time.side_effect = started
    else:
        process.create_time.return_value = started
    record = PidRecord(pid=os.getpid(), written_at=time.time())
    with (
        patch(f"{_CLI}.cmd_stop", return_value=0),
        patch(f"{_CLI}.cmd_start", return_value=start_rc),
        patch(f"{_CLI}.read_pid_record", return_value=record if recorded else None),
        patch(f"{_CLI}.psutil.Process", return_value=process),
        patch("time.sleep"),
    ):
        return cmd_restart(args)


def test_a_daemon_older_than_the_restart_is_no_success(
    args: argparse.Namespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _restart(args, started=time.time() - 60) == 1
    said = capsys.readouterr().err
    assert f"PID {os.getpid()}" in said
    assert "was already running before this restart" in said
    assert "restart" in said


def test_a_daemon_started_since_is_a_success(args: argparse.Namespace) -> None:
    assert _restart(args, started=time.time() + 1) == 0


def test_a_daemon_that_is_gone_again_is_no_success(
    args: argparse.Namespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _restart(args, started=psutil.NoSuchProcess(os.getpid())) == 1
    assert "exited" in capsys.readouterr().err


def test_a_start_time_that_cannot_be_read_is_said(
    args: argparse.Namespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _restart(args, started=psutil.AccessDenied(os.getpid())) == 0
    assert "could not be read" in capsys.readouterr().err


def test_a_daemon_with_no_record_is_said(
    args: argparse.Namespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _restart(args, started=time.time() + 1, recorded=False) == 0
    said = capsys.readouterr().err
    assert "WARNING" in said
    assert "not proven to be a new one" in said


def test_a_failed_start_keeps_its_own_code(
    args: argparse.Namespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _restart(args, started=time.time() - 60, start_rc=3) == 3
    assert "already running before" not in capsys.readouterr().err
