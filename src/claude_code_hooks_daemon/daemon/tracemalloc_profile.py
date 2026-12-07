"""Opt-in tracemalloc profile of a running daemon (Plan 00648 Task 1.2, GitHub #401).

Off by default and free when off: nothing here runs, and ``tracemalloc`` is never
started, unless ``HOOKS_DAEMON_TRACEMALLOC`` is truthy. When on, the daemon
traces its own allocations and writes ``tracemalloc.Snapshot`` files under
``<project>/untracked/tracemalloc/``: one final snapshot when the daemon shuts down
(:meth:`TracemallocProfiler.finish`) and, when
``HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS`` is set, one per interval. Only the
newest ``MAX_KEPT_SNAPSHOTS`` the profiler wrote are kept. Diff two snapshots with ``scripts/measure_daemon_memory.py diff``.

tracemalloc multiplies the process's memory use, so this is a diagnosis tool,
never a setting to leave on.
"""

from __future__ import annotations

import logging
import threading
import time
import tracemalloc
from collections.abc import Mapping
from pathlib import Path

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

ENABLE_ENV = "HOOKS_DAEMON_TRACEMALLOC"
INTERVAL_ENV = "HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS"
SNAPSHOT_DIRNAME = "tracemalloc"
SNAPSHOT_SUFFIX = ".snap"
TRACE_FRAMES = 1
# Snapshots are tens of MB on a long-running daemon: keep only the newest this many.
MAX_KEPT_SNAPSHOTS = 10
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})
_STOP_JOIN_SECONDS = 5.0


class SnapshotDumpError(RuntimeError):
    """A snapshot could not be written to its directory."""


class TracemallocProfiler:
    """Traces allocations and writes snapshots to ``out_dir``."""

    def __init__(self, out_dir: Path, interval_seconds: float | None) -> None:
        self.out_dir = out_dir
        self._interval = interval_seconds
        self._sequence = 0
        self._written: list[Path] = []
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        """True from :meth:`start` until :meth:`stop`."""
        return tracemalloc.is_tracing() and not self._stopped.is_set()

    def start(self) -> None:
        """Begin tracing, and the interval thread when an interval was set."""
        tracemalloc.start(TRACE_FRAMES)
        if self._interval is not None:
            self._thread = threading.Thread(
                target=self._run, name="tracemalloc-profile", daemon=True
            )
            self._thread.start()

    def dump(self) -> Path:
        """Write one snapshot and return its path.

        Raises:
            SnapshotDumpError: ``out_dir`` cannot be created or written.
        """
        with self._lock:
            self._sequence += 1
            path = self.out_dir / f"{time.strftime('%Y%m%dT%H%M%S')}-{self._sequence:05d}"
            path = path.with_suffix(SNAPSHOT_SUFFIX)
            try:
                self.out_dir.mkdir(parents=True, exist_ok=True)
                tracemalloc.take_snapshot().dump(str(path))
            except OSError as exc:
                raise SnapshotDumpError(
                    f"cannot write snapshot under {self.out_dir}: {exc}"
                ) from exc
            self._written.append(path)
            self._prune()
            return path

    def finish(self) -> None:
        """Write a final snapshot, then stop; a failed write is logged, never raised."""
        try:
            self.dump()
        except SnapshotDumpError as exc:
            log_and_continue(
                logger,
                exc,
                reason="Snapshot dump failed: the final snapshot of a diagnostic is one data point, and the daemon is shutting down regardless",
                level=logging.ERROR,
            )
        finally:
            self.stop()

    def _prune(self) -> None:
        """Delete the oldest snapshots this profiler wrote beyond ``MAX_KEPT_SNAPSHOTS``."""
        while len(self._written) > MAX_KEPT_SNAPSHOTS:
            oldest = self._written.pop(0)
            try:
                oldest.unlink(missing_ok=True)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="Snapshot prune failed: an old diagnostic snapshot that cannot be deleted costs disk, never the daemon",
                    level=logging.WARNING,
                )

    def stop(self) -> None:
        """Stop the interval thread and tracing; safe to call twice."""
        self._stopped.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(_STOP_JOIN_SECONDS)
        if tracemalloc.is_tracing():
            tracemalloc.stop()

    def _run(self) -> None:
        interval = self._interval or 0.0
        while not self._stopped.wait(interval):
            try:
                self.dump()
            except SnapshotDumpError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="Snapshot dump failed: a diagnostic snapshot that cannot be written costs one data point, never the daemon, and the next interval retries",
                    level=logging.ERROR,
                )


def _parse_enabled(environ: Mapping[str, str]) -> bool:
    raw = environ.get(ENABLE_ENV, "").strip().lower()
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    raise ValueError(f"{ENABLE_ENV} must be one of 1/true/yes/on or 0/false/no/off, got {raw!r}")


def _parse_interval(environ: Mapping[str, str]) -> float | None:
    raw = environ.get(INTERVAL_ENV, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{INTERVAL_ENV} must be a number of seconds, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{INTERVAL_ENV} must be above zero, got {raw!r}")
    return value


def start_if_enabled(project_root: Path, environ: Mapping[str, str]) -> TracemallocProfiler | None:
    """Start a profiler when ``HOOKS_DAEMON_TRACEMALLOC`` asks for one, else None.

    Raises:
        ValueError: either variable holds a value that is not understood.
    """
    if not _parse_enabled(environ):
        return None
    interval = _parse_interval(environ)
    profiler = TracemallocProfiler(project_root / "untracked" / SNAPSHOT_DIRNAME, interval)
    profiler.start()
    logger.warning(
        "tracemalloc profiling is ON (%s): memory use is inflated; snapshots go to %s",
        ENABLE_ENV,
        profiler.out_dir,
    )
    return profiler
