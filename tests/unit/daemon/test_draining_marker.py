"""A daemon that has begun shutting down is spared by enforcement (Plan 00648 Task 3.1 review).

On shutdown the daemon unlinks its socket and PID file first, then drains
in-flight calls. Its listener stays bound to the unlinked path, so a successor's
``enforce_single_daemon`` would see a serving peer and SIGTERM/SIGKILL it,
dropping the calls it is still answering. The daemon therefore writes a marker
at shutdown start; enforcement spares a pid whose marker is fresh.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.enforcement import enforce_single_daemon
from claude_code_hooks_daemon.daemon.paths import (
    clear_draining,
    draining_marker_path,
    is_draining,
    mark_draining,
    process_start_ticks,
    remove_stale_draining_markers,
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


def test_drain_bound_is_the_sum_of_one_term_per_shutdown_step() -> None:
    """Each wait server.py's shutdown makes has a term; the bound is exactly their sum."""
    terms = (
        Timeout.DAEMON_BACKLOG_SETTLE,
        Timeout.DAEMON_ACTIVE_REQUEST_DRAIN,
        Timeout.DAEMON_ACTIVE_REQUEST_DRAIN_POLL,
        Timeout.DAEMON_DEBOUNCER_STOP,
        Timeout.DAEMON_REPAIR_STOP_DEADLINE,
        Timeout.DAEMON_CONNECTION_CLOSE_GRACE,
        Timeout.DAEMON_ABORT_WAIT,
    )
    assert Timeout.DAEMON_DRAIN_BOUND == pytest.approx(sum(terms))
    assert Timeout.DAEMON_REPAIR_STOP_DEADLINE == 2 * Timeout.DAEMON_REPAIR_STOP_GRACE


def test_the_waits_after_the_drain_fit_the_margin_the_sigterm_grace_gives_them() -> None:
    after_drain = (
        Timeout.DAEMON_DEBOUNCER_STOP
        + Timeout.DAEMON_REPAIR_STOP_DEADLINE
        + Timeout.DAEMON_CONNECTION_CLOSE_GRACE
        + Timeout.DAEMON_ABORT_WAIT
    )
    assert after_drain <= Timeout.DAEMON_SHUTDOWN_AFTER_DRAIN_MARGIN


def test_marker_max_age_outlasts_the_whole_drain() -> None:
    """A marker must not expire while the drain it announces can still be running."""
    assert Timeout.DAEMON_DRAINING_MARKER_MAX_AGE > Timeout.DAEMON_DRAIN_BOUND


def test_an_empty_marker_spares_while_young_and_not_once_old(tmp_path: Path) -> None:
    """A reader that finds the marker empty must not conclude there is no drain."""
    pid_path = tmp_path / "d.pid"
    marker = draining_marker_path(pid_path, 4242)
    marker.write_text("")
    assert is_draining(pid_path, 4242, _BOUND)
    old = time.time() - _BOUND - 5
    os.utime(marker, (old, old))
    assert not is_draining(pid_path, 4242, _BOUND)


def test_start_keeps_a_young_unparsable_marker_and_removes_an_old_one(tmp_path: Path) -> None:
    pid_path = tmp_path / "d.pid"
    young = draining_marker_path(pid_path, 4242)
    young.write_text("")
    old_marker = draining_marker_path(pid_path, 4243)
    old_marker.write_text("garbage")
    old = time.time() - _BOUND - 5
    os.utime(old_marker, (old, old))
    remove_stale_draining_markers(pid_path, _BOUND)
    assert young.exists()
    assert not old_marker.exists()


def test_the_marker_is_written_by_rename_never_truncated_in_place(tmp_path: Path) -> None:
    """A reader polling through repeated marks never sees an empty marker."""
    pid_path = tmp_path / "d.pid"
    marker = draining_marker_path(pid_path, os.getpid())
    mark_draining(pid_path, os.getpid())
    stop = threading.Event()
    seen: list[str] = []

    def read_loop() -> None:
        while not stop.is_set():
            seen.append(marker.read_text())

    reader = threading.Thread(target=read_loop)
    reader.start()
    for _ in range(300):
        mark_draining(pid_path, os.getpid())
    stop.set()
    reader.join()
    assert seen
    assert "" not in seen
    assert [p.name for p in tmp_path.iterdir()] == [marker.name], "no temp file is left behind"


def test_marker_records_pid_and_start_time(tmp_path: Path) -> None:
    pid_path = tmp_path / "d.pid"
    mark_draining(pid_path, os.getpid())
    text = draining_marker_path(pid_path, os.getpid()).read_text()
    assert text == f"{os.getpid()}:{process_start_ticks(os.getpid())}"
    assert process_start_ticks(os.getpid())


def test_a_reused_pid_with_another_start_time_is_not_spared(tmp_path: Path) -> None:
    """A marker written by a dead daemon must not spare a new process on its pid."""
    pid_path = tmp_path / "d.pid"
    draining_marker_path(pid_path, os.getpid()).write_text(f"{os.getpid()}:1")
    assert not is_draining(pid_path, os.getpid(), _BOUND)
    mark_draining(pid_path, os.getpid())
    assert is_draining(pid_path, os.getpid(), _BOUND)


def test_start_removes_markers_of_gone_or_reused_pids(tmp_path: Path) -> None:
    pid_path = tmp_path / "d.pid"
    gone = draining_marker_path(pid_path, 2**22 + 12345)
    gone.write_text(f"{2**22 + 12345}:99")
    reused = draining_marker_path(pid_path, os.getpid())
    reused.write_text(f"{os.getpid()}:1")
    live_pid = os.getppid()
    mark_draining(pid_path, live_pid)
    kept = draining_marker_path(pid_path, live_pid)
    remove_stale_draining_markers(pid_path, _BOUND)
    assert not gone.exists()
    assert not reused.exists()
    assert kept.exists()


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
