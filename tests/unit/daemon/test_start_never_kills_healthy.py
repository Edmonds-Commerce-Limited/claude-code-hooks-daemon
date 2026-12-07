"""Plan 00647 (#382): a start never kills a healthy daemon of its own project.

Covers the layers: ``cmd_start`` reuses a daemon found through the discovery
file, ``enforce_single_daemon`` spares that same daemon (one shared predicate),
and an env override that cannot belong to the current user is ignored with a
warning everywhere an override is read.
"""

import argparse
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from claude_code_hooks_daemon.daemon import cli as daemon_cli
from claude_code_hooks_daemon.daemon import paths as daemon_paths
from claude_code_hooks_daemon.daemon.cli import cmd_start
from claude_code_hooks_daemon.daemon.enforcement import (
    enforce_single_daemon,
    live_discovered_daemon,
)
from claude_code_hooks_daemon.daemon.server import _SocketLiveness
from claude_code_hooks_daemon.install import transport_verify

_CLI = "claude_code_hooks_daemon.daemon.cli"
_ENF = "claude_code_hooks_daemon.daemon.enforcement"

# Far from any real uid: a CI runner is uid 1001, and the computed default
# runtime directory is /run/user/<real uid>, which would collide with a
# fabricated "other" uid and make the ignored-override assertions meaningless.
_USER_UID = 41000
_OTHER_UID = 41001


@pytest.fixture
def as_user() -> Iterator[None]:
    """Run as an unprivileged uid: root is exempt from override validation."""
    with patch.object(os, "getuid", return_value=_USER_UID):
        yield


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: Any) -> None:
    monkeypatch.delenv("CLAUDE_HOOKS_SOCKET_PATH", raising=False)
    monkeypatch.delenv("CLAUDE_HOOKS_PID_PATH", raising=False)
    monkeypatch.delenv("HOOKS_DAEMON_EVENTS_DIR", raising=False)
    daemon_paths._WARNED_FOREIGN_OVERRIDES.clear()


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
            patch(f"{_ENF}.read_pid_file", side_effect=fake_pid),
            patch(f"{_ENF}.read_socket_discovery_file", return_value=real_sock),
            patch(f"{_ENF}._socket_is_live", side_effect=lambda p: p == real_sock),
            patch(f"{_ENF}.bound_socket_paths", return_value=[str(real_sock)]),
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


class TestSharedLivePredicate:
    """Finding 4: reuse and spare share one definition of a live discovered daemon."""

    def test_returns_socket_and_pid_when_socket_and_pid_are_live(self, tmp_path: Path) -> None:
        published = tmp_path / "real" / "daemon.sock"
        with (
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", return_value=True),
            patch(f"{_ENF}.read_pid_file", return_value=4242) as read_pid,
            patch(f"{_ENF}.bound_socket_paths", return_value=[str(published)]),
        ):
            found = live_discovered_daemon(tmp_path, tmp_path / "other.sock")
        assert found == (published, 4242)
        assert read_pid.call_args.kwargs.get("verify_daemon") is True

    def test_none_when_pid_is_bound_to_some_other_socket(self, tmp_path: Path) -> None:
        """A reused pid that is another hooks-daemon server is not this socket's owner."""
        published = tmp_path / "real" / "daemon.sock"
        with (
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", return_value=True),
            patch(f"{_ENF}.read_pid_file", return_value=4242),
            patch(f"{_ENF}.bound_socket_paths", return_value=[str(tmp_path / "else.sock")]),
        ):
            assert live_discovered_daemon(tmp_path, tmp_path / "other.sock") is None

    def test_none_when_pid_sockets_cannot_be_read(self, tmp_path: Path) -> None:
        published = tmp_path / "real" / "daemon.sock"
        with (
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", return_value=True),
            patch(f"{_ENF}.read_pid_file", return_value=4242),
            patch(f"{_ENF}.bound_socket_paths", side_effect=OSError("gone")),
        ):
            assert live_discovered_daemon(tmp_path, tmp_path / "other.sock") is None

    def test_none_when_pid_is_not_a_live_daemon(self, tmp_path: Path) -> None:
        published = tmp_path / "real" / "daemon.sock"
        with (
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", return_value=True),
            patch(f"{_ENF}.read_pid_file", return_value=None),
        ):
            assert live_discovered_daemon(tmp_path, tmp_path / "other.sock") is None

    def test_none_when_socket_is_not_live(self, tmp_path: Path) -> None:
        published = tmp_path / "real" / "daemon.sock"
        with (
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", return_value=False),
            patch(f"{_ENF}.read_pid_file", return_value=4242),
        ):
            assert live_discovered_daemon(tmp_path, tmp_path / "other.sock") is None

    def test_none_when_discovered_socket_is_the_computed_one(self, tmp_path: Path) -> None:
        published = tmp_path / "daemon.sock"
        with patch(f"{_ENF}.read_socket_discovery_file", return_value=published):
            assert live_discovered_daemon(tmp_path, published) is None

    def test_none_without_a_discovery_file(self, tmp_path: Path) -> None:
        with patch(f"{_ENF}.read_socket_discovery_file", return_value=None):
            assert live_discovered_daemon(tmp_path, tmp_path / "x.sock") is None


class TestEnforceSparesPublishedSocketOwner:
    """Task 1.3: the owner of the discovery file's live socket is never signalled."""

    def _enforce(
        self, tmp_path: Path, published: Path, healthy: int, orphan: int, pid_verified: bool
    ) -> MagicMock:
        config = MagicMock()
        config.daemon.enforce_single_daemon_process = True
        current = os.getpid()

        def fake_pid(path: str, *args: Any, **kwargs: Any) -> int | None:
            if path != str(published.with_suffix(".pid")):
                return None
            return healthy if pid_verified else None

        with (
            patch(f"{_ENF}.is_container_environment", return_value=True),
            patch(f"{_ENF}.find_all_daemon_processes", return_value=[current, healthy, orphan]),
            patch(f"{_ENF}.read_socket_discovery_file", return_value=published),
            patch(f"{_ENF}._socket_is_live", side_effect=lambda p: p == published),
            patch(f"{_ENF}.read_pid_file", side_effect=fake_pid),
            patch(f"{_ENF}.bound_socket_paths", return_value=[str(published)]),
            patch(f"{_ENF}._serving_only", side_effect=lambda pids: pids),
            patch(f"{_ENF}._stop_peer_daemon", return_value=None) as mock_stop,
        ):
            enforce_single_daemon(
                config=config,
                pid_path=tmp_path / "other.pid",
                project_root=tmp_path,
                socket_path=tmp_path / "other.sock",
            )
        return mock_stop

    def test_spares_healthy_and_kills_only_the_orphan(self, tmp_path: Path) -> None:
        current = os.getpid()
        healthy, orphan = current + 1000, current + 2000
        mock_stop = self._enforce(
            tmp_path, tmp_path / "real" / "daemon.sock", healthy, orphan, pid_verified=True
        )
        stopped = [call.args[0] for call in mock_stop.call_args_list]
        assert stopped == [orphan]

    def test_pid_not_verified_means_not_spared(self, tmp_path: Path) -> None:
        """Same predicate as cmd_start: a socket without a verified pid is not reused."""
        current = os.getpid()
        healthy, orphan = current + 1000, current + 2000
        mock_stop = self._enforce(
            tmp_path, tmp_path / "real" / "daemon.sock", healthy, orphan, pid_verified=False
        )
        stopped = sorted(call.args[0] for call in mock_stop.call_args_list)
        assert stopped == [healthy, orphan]


class TestForeignOverrideIgnored:
    """Task 2.1/2.2: an override that cannot belong to this user is ignored."""

    def test_other_uid_runtime_dir_socket_override_ignored(
        self,
        as_user: None,
        tmp_path: Path,
        monkeypatch: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", f"/run/user/{_OTHER_UID}/hd/daemon.sock")
        result = daemon_paths.get_socket_path(tmp_path)
        assert not str(result).startswith(f"/run/user/{_OTHER_UID}")
        err = capsys.readouterr().err
        assert "CLAUDE_HOOKS_SOCKET_PATH" in err
        assert f"/run/user/{_OTHER_UID}" in err

    def test_other_uid_runtime_dir_pid_override_ignored(
        self, as_user: None, tmp_path: Path, monkeypatch: Any
    ) -> None:
        monkeypatch.setenv("CLAUDE_HOOKS_PID_PATH", f"/run/user/{_OTHER_UID}/hd/daemon.pid")
        result = daemon_paths.get_pid_path(tmp_path)
        assert not str(result).startswith(f"/run/user/{_OTHER_UID}")

    def test_root_may_use_any_runtime_dir(self) -> None:
        with patch.object(os, "getuid", return_value=0):
            assert daemon_paths.foreign_override_reason(f"/run/user/{_OTHER_UID}/x.sock") is None

    def test_unwritable_directory_ignored(
        self, as_user: None, tmp_path: Path, monkeypatch: Any
    ) -> None:
        override = tmp_path / "d" / "daemon.sock"
        override.parent.mkdir()
        with patch.object(os, "access", return_value=False):
            monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", str(override))
            result = daemon_paths.get_socket_path(tmp_path)
        assert result != override

    def test_writable_directory_owned_by_someone_else_honoured(
        self, as_user: None, tmp_path: Path
    ) -> None:
        """Ownership is not the test: a bind-mounted, writable directory is usable."""
        override = tmp_path / "d" / "daemon.sock"
        override.parent.mkdir()
        # The directory is owned by this process's real uid, not the patched
        # _USER_UID, so an ownership test would reject it; writability accepts it.
        with patch.object(os, "access", return_value=True):
            assert daemon_paths.foreign_override_reason(override) is None

    def test_parent_root_is_foreign_when_unwritable(self, as_user: None) -> None:
        """/x.sock has parent /: the reference behaviour init.sh must match."""
        with patch.object(os, "access", return_value=False):
            reason = daemon_paths.foreign_override_reason("/x.sock")
        assert reason is not None
        assert "not writable" in reason

    def test_own_runtime_dir_override_honoured(self, as_user: None) -> None:
        own = f"/run/user/{_USER_UID}/hd/daemon.sock"
        assert daemon_paths.foreign_override_reason(own) is None

    def test_own_directory_override_honoured(self, tmp_path: Path, monkeypatch: Any) -> None:
        override = tmp_path / "daemon.sock"
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", str(override))
        assert daemon_paths.get_socket_path(tmp_path) == override

    def test_nonexistent_parent_honoured(self, tmp_path: Path) -> None:
        assert daemon_paths.foreign_override_reason(tmp_path / "nope" / "x.sock") is None

    def test_uninspectable_parent_is_foreign(self, as_user: None, tmp_path: Path) -> None:
        with patch.object(Path, "exists", side_effect=PermissionError("denied")):
            reason = daemon_paths.foreign_override_reason(tmp_path / "x.sock")
        assert reason is not None
        assert "cannot be inspected" in reason

    def test_warning_emitted_once_per_value(
        self, as_user: None, monkeypatch: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("CLAUDE_HOOKS_PID_PATH", f"/run/user/{_OTHER_UID}/x.pid")
        assert daemon_paths.usable_env_override("CLAUDE_HOOKS_PID_PATH") is None
        assert daemon_paths.usable_env_override("CLAUDE_HOOKS_PID_PATH") is None
        assert capsys.readouterr().err.count("WARNING") == 1


class TestRejectedOverrideIsNotExplicit:
    """Finding 2: a rejected override must not switch discovery reconciliation off."""

    def test_resolve_effective_daemon_adopts_discovered_when_override_foreign(
        self, as_user: None, tmp_path: Path, monkeypatch: Any
    ) -> None:
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", f"/run/user/{_OTHER_UID}/hd/daemon.sock")
        discovered = tmp_path / "real" / "daemon.sock"

        def fake_pid(path: str, verify_daemon: bool = False) -> int | None:
            return 77 if path == str(discovered.with_suffix(".pid")) else None

        with (
            patch(f"{_CLI}.read_socket_discovery_file", return_value=discovered),
            patch(f"{_CLI}.read_pid_file", side_effect=fake_pid),
        ):
            socket_path, _pid, warning = daemon_cli._resolve_effective_daemon(
                argparse.Namespace(socket=None, pid_file=None), tmp_path
            )
        assert socket_path == discovered
        assert warning is not None

    def test_resolve_events_dir_ignores_foreign_override(
        self, as_user: None, tmp_path: Path, monkeypatch: Any
    ) -> None:
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", f"/run/user/{_OTHER_UID}/hd/daemon.sock")
        assert transport_verify.resolve_events_dir(tmp_path) == (
            daemon_paths.get_event_socket_dir(tmp_path)
        )
