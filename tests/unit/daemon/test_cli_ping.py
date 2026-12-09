"""``ping`` exits 0 only when the daemon answers a request over its socket."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import cmd_ping


def _ping(
    tmp_path: Path,
    *,
    pid: int | None = 12345,
    response: dict[str, Any] | None = None,
    raises: Exception | None = None,
) -> int:
    with (
        patch.object(cli, "read_pid_file", return_value=pid),
        patch.object(cli, "get_project_path", return_value=tmp_path),
        patch.object(
            cli,
            "_resolve_effective_daemon",
            return_value=(tmp_path / "d.sock", tmp_path / "d.pid", None),
        ),
        patch.object(cli, "send_daemon_request", return_value=response, side_effect=raises),
    ):
        return cmd_ping(argparse.Namespace(project_root=None))


class TestCmdPing:
    """Exit code reflects whether the daemon ANSWERED, not whether it is degraded."""

    def test_answering_daemon_exits_zero(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, response={"result": {"status": "healthy"}}) == 0

    def test_degraded_but_answering_daemon_exits_zero(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, response={"result": {"status": "degraded"}}) == 0

    def test_no_response_exits_one(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, response=None) == 1

    def test_error_response_exits_one(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, response={"error": "boom"}) == 1

    def test_no_pid_exits_one(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, pid=None, response={"result": {}}) == 1

    def test_request_raising_exits_one(self, tmp_path: Path) -> None:
        assert _ping(tmp_path, raises=OSError("socket gone")) == 1

    def test_failure_reason_is_printed(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _ping(tmp_path, response=None)
        assert "no response" in capsys.readouterr().out
