"""A daemon that has begun shutting down is spared by enforcement (Plan 00648 Task 3.1 review).

On shutdown the daemon unlinks its socket and PID file first, then drains
in-flight calls. Its listener stays bound to the unlinked path, so a successor's
``enforce_single_daemon`` would see a serving peer and SIGTERM/SIGKILL it,
dropping the calls it is still answering. The daemon therefore writes a marker
at shutdown start; enforcement spares a pid whose marker is fresh.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.enforcement import enforce_single_daemon
from claude_code_hooks_daemon.daemon.paths import (
    clear_draining,
    draining_marker_path,
    is_draining,
    mark_draining,
)
from claude_code_hooks_daemon.utils.safe_signal import DaemonStop

_BOUND = Timeout.DAEMON_SHUTDOWN
_STOP = "claude_code_hooks_daemon.daemon.enforcement.stop_verified_daemon"
_SERVES = "claude_code_hooks_daemon.daemon.enforcement._serves_a_socket"
_FIND = "claude_code_hooks_daemon.daemon.enforcement.find_all_daemon_processes"
_CONTAINER = "claude_code_hooks_daemon.daemon.enforcement.is_container_environment"


def test_a_marked_pid_is_draining(tmp_path: Path) -> None:
    pid_path = tmp_path / "d.pid"
    assert not is_draining(pid_path, 4242, _BOUND)
    mark_draining(pid_path, 4242)
    assert is_draining(pid_path, 4242, _BOUND)
    assert not is_draining(pid_path, 4243, _BOUND), "the marker names one pid"


def test_clear_removes_the_marker_and_tolerates_a_missing_one(tmp_path: Path) -> None:
    pid_path = tmp_path / "d.pid"
    mark_draining(pid_path, 4242)
    clear_draining(pid_path, 4242)
    assert not draining_marker_path(pid_path, 4242).exists()
    clear_draining(pid_path, 4242)


def test_a_stale_marker_no_longer_spares(tmp_path: Path) -> None:
    """A drain is bounded, so a marker older than one cannot spare a reused pid."""
    pid_path = tmp_path / "d.pid"
    mark_draining(pid_path, 4242)
    marker = draining_marker_path(pid_path, 4242)
    old = time.time() - Timeout.DAEMON_SHUTDOWN - 5
    os.utime(marker, (old, old))
    assert not is_draining(pid_path, 4242, _BOUND)


def _enforce(tmp_path: Path, peers: list[int]) -> MagicMock:
    config = MagicMock()
    config.daemon.enforce_single_daemon_process = True
    with (
        patch(_CONTAINER, return_value=True),
        patch(_FIND, return_value=[os.getpid(), *peers]),
        patch(_SERVES, return_value=True),
        patch(_STOP, return_value=DaemonStop.TERMINATED) as stop,
    ):
        enforce_single_daemon(
            config=config,
            pid_path=tmp_path / "d.pid",
            project_root=tmp_path,
            socket_path=tmp_path / "d.sock",
        )
    return stop


def test_enforcement_spares_a_draining_peer_and_still_stops_another(tmp_path: Path) -> None:
    draining, orphan = os.getpid() + 1000, os.getpid() + 2000
    mark_draining(tmp_path / "d.pid", draining)
    stop = _enforce(tmp_path, [draining, orphan])
    stopped = [call.args[0] for call in stop.call_args_list]
    assert stopped == [orphan]


def test_enforcement_stops_a_peer_whose_marker_is_gone(tmp_path: Path) -> None:
    peer = os.getpid() + 1000
    mark_draining(tmp_path / "d.pid", peer)
    clear_draining(tmp_path / "d.pid", peer)
    stop = _enforce(tmp_path, [peer])
    assert [call.args[0] for call in stop.call_args_list] == [peer]
