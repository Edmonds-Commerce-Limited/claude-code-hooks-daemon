"""Shutdown's removal of the socket, PID file and events dir is race-tolerant and ownership-checked.

v3.77.0 Step 10 review findings S1 and S2: ``_release_runtime_paths`` used an
exists-then-unlink with no error handling (a concurrent removal aborted shutdown
before ``shutdown_event`` was set), and removed whatever the paths named, even a
successor daemon's files.
"""

import asyncio
import os
import tempfile
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import DaemonConfig, LogLevel
from claude_code_hooks_daemon.core.front_controller import FrontController
from claude_code_hooks_daemon.daemon.server import HooksDaemon

_OTHER_PID = 2**22 + 12345


@pytest.fixture
def untracked_dir() -> Generator[Path, None, None]:
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


def _daemon(untracked_dir: Path) -> HooksDaemon:
    config = DaemonConfig(
        socket_path=untracked_dir / "daemon.sock",
        pid_file_path=untracked_dir / "daemon.pid",
        idle_timeout_seconds=600,
        log_level=LogLevel.DEBUG,
    )
    return HooksDaemon(config=config, controller=FrontController(event_name="PreToolUse"))


def _own(daemon: HooksDaemon, pid: int) -> tuple[Path, Path]:
    """Create a socket-like file and a PID file; record the socket as bound by ``daemon``."""
    socket_path = daemon.config.socket_path_obj
    pid_path = daemon.config.pid_file_path_obj
    assert socket_path is not None and pid_path is not None
    socket_path.write_text("")
    pid_path.write_text(f"{pid}\n")
    stat = socket_path.stat()
    daemon._bound_socket_identity = (stat.st_dev, stat.st_ino)
    return socket_path, pid_path


class TestOwnership:
    def test_removes_paths_this_daemon_owns(self, untracked_dir: Path) -> None:
        daemon = _daemon(untracked_dir)
        socket_path, pid_path = _own(daemon, os.getpid())

        daemon._release_runtime_paths()

        assert not socket_path.exists()
        assert not pid_path.exists()

    def test_leaves_pid_file_naming_another_process(self, untracked_dir: Path) -> None:
        daemon = _daemon(untracked_dir)
        socket_path, pid_path = _own(daemon, _OTHER_PID)

        daemon._release_runtime_paths()

        assert pid_path.read_text() == f"{_OTHER_PID}\n"
        assert not socket_path.exists()

    def test_leaves_socket_replaced_by_a_successor(self, untracked_dir: Path) -> None:
        daemon = _daemon(untracked_dir)
        socket_path, pid_path = _own(daemon, os.getpid())
        # A live listener keeps its bound inode, so the successor's entry can never
        # reuse that inode number; hold it open the same way.
        with socket_path.open("rb"):
            socket_path.unlink()
            socket_path.write_text("successor")

            daemon._release_runtime_paths()

        assert socket_path.read_text() == "successor"
        assert not pid_path.exists()

    def test_leaves_socket_when_identity_was_never_recorded(self, untracked_dir: Path) -> None:
        daemon = _daemon(untracked_dir)
        socket_path, _ = _own(daemon, os.getpid())
        daemon._bound_socket_identity = None

        daemon._release_runtime_paths()

        assert socket_path.exists()

    def test_leaves_events_dir_when_pid_file_is_not_ours(self, untracked_dir: Path) -> None:
        from claude_code_hooks_daemon.daemon.paths import get_event_socket_dir_from_untracked

        daemon = _daemon(untracked_dir)
        _own(daemon, _OTHER_PID)
        events_dir = get_event_socket_dir_from_untracked(untracked_dir)
        events_dir.mkdir(parents=True)

        daemon._release_runtime_paths()

        assert events_dir.exists()

    def test_removes_events_dir_when_pid_file_is_ours(self, untracked_dir: Path) -> None:
        from claude_code_hooks_daemon.daemon.paths import get_event_socket_dir_from_untracked

        daemon = _daemon(untracked_dir)
        _own(daemon, os.getpid())
        events_dir = get_event_socket_dir_from_untracked(untracked_dir)
        events_dir.mkdir(parents=True)

        daemon._release_runtime_paths()

        assert not events_dir.exists()


class TestRaceTolerance:
    @pytest.mark.parametrize("error", [FileNotFoundError("gone"), PermissionError("denied")])
    def test_unlink_failure_never_raises(self, untracked_dir: Path, error: OSError) -> None:
        daemon = _daemon(untracked_dir)
        _own(daemon, os.getpid())

        with patch.object(Path, "unlink", side_effect=error):
            daemon._release_runtime_paths()

    @pytest.mark.anyio
    async def test_shutdown_still_sets_event_when_paths_vanish_mid_removal(
        self, untracked_dir: Path
    ) -> None:
        daemon = _daemon(untracked_dir)
        _own(daemon, os.getpid())

        with patch.object(Path, "unlink", side_effect=FileNotFoundError("gone")):
            await daemon.shutdown()

        assert daemon.shutdown_event.is_set()
        await asyncio.sleep(0)
