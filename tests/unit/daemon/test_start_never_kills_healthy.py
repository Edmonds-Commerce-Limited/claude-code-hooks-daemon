"""Plan 00647 (#382): a start never kills a healthy daemon of its own project.

Covers the three layers: ``cmd_start`` reuses a daemon found through the
discovery file, ``enforce_single_daemon`` spares a daemon whose published
socket is live, and an env override that cannot belong to the current user is
ignored with a warning.
"""

import argparse
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from claude_code_hooks_daemon.daemon import paths as daemon_paths
from claude_code_hooks_daemon.daemon.cli import cmd_start
from claude_code_hooks_daemon.daemon.enforcement import enforce_single_daemon
from claude_code_hooks_daemon.daemon.server import _SocketLiveness

_CLI = "claude_code_hooks_daemon.daemon.cli"
_ENF = "claude_code_hooks_daemon.daemon.enforcement"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: Any) -> None:
    monkeypatch.delenv("CLAUDE_HOOKS_SOCKET_PATH", raising=False)
    monkeypatch.delenv("CLAUDE_HOOKS_PID_PATH", raising=False)
    getattr(daemon_paths, "_WARNED_FOREIGN_OVERRIDES", set()).clear()


class TestCmdStartReusesDiscoveredDaemon:
    """Task 1.1/1.2: a stale override must not lead to enforcement."""

    def test_start_with_stale_override_reuses_and_does_not_enforce(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        override_sock = tmp_path / "other" / "daemon.sock"
        real_sock = tmp_path / "real" / "daemon.sock"
        args = argparse.Namespace(project_root=tmp_path)

        def fake_pid(path: str, verify_daemon: bool = False) -> int | None:
            return 4242 if path == str(real_sock.with_suffix(".pid")) and verify_daemon else None

        def fake_liveness(path: Path) -> _SocketLiveness:
            return _SocketLiveness.LIVE if path == real_sock else _SocketLiveness.NOT_LIVE

        with (
            patch(f"{_CLI}.get_project_path", return_value=tmp_path),
            patch(f"{_CLI}.get_socket_path", return_value=override_sock),
            patch(f"{_CLI}.get_pid_path", return_value=override_sock.with_suffix(".pid")),
            patch(f"{_CLI}.read_pid_file", side_effect=fake_pid),
            patch(f"{_CLI}.read_socket_discovery_file", return_value=real_sock),
            patch(f"{_CLI}._socket_liveness_sync", side_effect=fake_liveness),
            patch(f"{_CLI}.enforce_single_daemon") as mock_enforce,
            patch(f"{_CLI}.cleanup_stale_daemon_files", return_value=0),
            patch(f"{_CLI}.cleanup_stale_session_dirs", return_value=0),
            patch(f"{_CLI}.write_cleanup_status"),
            patch("os.fork") as mock_fork,
        ):
            result = cmd_start(args)

        assert result == 0
        mock_enforce.assert_not_called()
        mock_fork.assert_not_called()
        err = capsys.readouterr().err
        assert str(real_sock) in err
        assert str(override_sock) in err
        assert "CLAUDE_HOOKS_SOCKET_PATH" in err


class TestEnforceSparesPublishedSocketOwner:
    """Task 1.3: the owner of the discovery file's live socket is never signalled."""

    def test_spares_daemon_whose_published_socket_is_live(self, tmp_path: Path) -> None:
        published = tmp_path / "real" / "daemon.sock"
        config = MagicMock()
        config.daemon.enforce_single_daemon_process = True
        current = os.getpid()
        healthy = current + 1000

        def fake_pid(path: str, *args: Any, **kwargs: Any) -> int | None:
            return healthy if path == str(published.with_suffix(".pid")) else None

        with (
            patch(f"{_ENF}.is_container_environment", return_value=True),
            patch(f"{_ENF}.find_all_daemon_processes", return_value=[current, healthy]),
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", side_effect=lambda p: p == published),
            patch(f"{_ENF}.read_pid_file", side_effect=fake_pid),
            patch(f"{_ENF}._serves_a_socket", return_value=True),
            patch(f"{_ENF}.stop_verified_daemon") as mock_stop,
        ):
            enforce_single_daemon(
                config=config,
                pid_path=tmp_path / "other.pid",
                project_root=tmp_path,
                socket_path=tmp_path / "other.sock",
            )

        mock_stop.assert_not_called()


class TestForeignOverrideIgnored:
    """Task 2.1/2.2: an override that cannot belong to this user is ignored."""

    def test_other_uid_runtime_dir_socket_override_ignored(
        self,
        tmp_path: Path,
        monkeypatch: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        other = os.getuid() + 1
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", f"/run/user/{other}/hd/daemon.sock")
        result = daemon_paths.get_socket_path(tmp_path)
        assert not str(result).startswith(f"/run/user/{other}")
        err = capsys.readouterr().err
        assert "CLAUDE_HOOKS_SOCKET_PATH" in err
        assert f"/run/user/{other}" in err

    def test_other_uid_runtime_dir_pid_override_ignored(
        self, tmp_path: Path, monkeypatch: Any
    ) -> None:
        other = os.getuid() + 1
        monkeypatch.setenv("CLAUDE_HOOKS_PID_PATH", f"/run/user/{other}/hd/daemon.pid")
        result = daemon_paths.get_pid_path(tmp_path)
        assert not str(result).startswith(f"/run/user/{other}")

    def test_directory_owned_by_another_uid_ignored(self, tmp_path: Path, monkeypatch: Any) -> None:
        override = tmp_path / "d" / "daemon.sock"
        override.parent.mkdir()
        with patch.object(daemon_paths.os, "getuid", return_value=os.getuid() + 1):
            monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", str(override))
            result = daemon_paths.get_socket_path(tmp_path)
        assert result != override

    def test_own_runtime_dir_override_honoured(self, tmp_path: Path, monkeypatch: Any) -> None:
        own = f"/run/user/{os.getuid()}/hd/daemon.sock"
        assert daemon_paths.foreign_override_reason(own) is None

    def test_own_directory_override_honoured(self, tmp_path: Path, monkeypatch: Any) -> None:
        override = tmp_path / "daemon.sock"
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", str(override))
        assert daemon_paths.get_socket_path(tmp_path) == override

    def test_nonexistent_parent_honoured(self, tmp_path: Path) -> None:
        assert daemon_paths.foreign_override_reason(tmp_path / "nope" / "x.sock") is None

    def test_uninspectable_parent_is_foreign(self, tmp_path: Path) -> None:
        with (
            patch.object(Path, "exists", return_value=True),
            patch.object(Path, "stat", side_effect=PermissionError("denied")),
        ):
            reason = daemon_paths.foreign_override_reason(tmp_path / "x.sock")
        assert reason is not None
        assert "cannot be inspected" in reason

    def test_warning_emitted_once_per_value(
        self, monkeypatch: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        other = os.getuid() + 1
        monkeypatch.setenv("CLAUDE_HOOKS_PID_PATH", f"/run/user/{other}/x.pid")
        assert daemon_paths.usable_env_override("CLAUDE_HOOKS_PID_PATH") is None
        assert daemon_paths.usable_env_override("CLAUDE_HOOKS_PID_PATH") is None
        assert capsys.readouterr().err.count("WARNING") == 1
