#!/usr/bin/env python3
"""Sample a running daemon's memory and I/O counters, read-only (Plan 00658 Task 1.3).

Appends one JSON line per interval to the output file: UTC time and epoch, the 1/5/15-minute
load average, VmRSS, VmHWM, RssAnon, RssFile, VmSwap and Threads from ``status``, Rss, Pss,
Pss_Anon, Anonymous and Private_Dirty from ``smaps_rollup``, the ``io`` counters, user plus
system CPU seconds from ``stat`` and the open fd count.

It only READS ``/proc``: it never signals, connects to or reconfigures the daemon, and it
does not touch ``clear_refs``, so VmHWM is the daemon's own lifetime peak. Without ``--pid``
it reads the PID from ``--pid-file``, by default the installed daemon's
``<main checkout>/untracked/daemon-<host>.pid`` (a plan worktree has no daemon of its own,
so the main checkout is found through git). It stops after ``--duration`` seconds or when
the process exits, writing a final ``"exited": true`` line in that case.

Usage:
    python scripts/perf/rss_sampler.py OUT.jsonl [--pid PID | --pid-file PATH]
        [--interval SECONDS] [--duration SECONDS]

Any interpreter of 3.11 or later runs it; it imports nothing from the daemon package.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

try:
    from perf_common import (
        PROC_ROOT,
        TICK_HZ,
        default_hostname,
        fd_count,
        host_suffix,
        main_checkout,
        read_cpu,
        read_io,
        read_smaps_rollup,
        read_status,
    )
except ModuleNotFoundError:
    # Loaded by file path (importlib in tests): prime this script's own directory so the
    # shared sibling module resolves, then import for real.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf_common import (
        PROC_ROOT,
        TICK_HZ,
        default_hostname,
        fd_count,
        host_suffix,
        main_checkout,
        read_cpu,
        read_io,
        read_smaps_rollup,
        read_status,
    )

__all__ = ["TICK_HZ", "main_checkout"]

DEFAULT_INTERVAL_S: Final[float] = 3600.0
DEFAULT_DURATION_S: Final[float] = 3600.0
LOADAVG_DECIMALS: Final[int] = 2
EPOCH_DECIMALS: Final[int] = 3


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="seconds")


def sample(pid: int, *, proc_root: Path = PROC_ROOT, now: float | None = None) -> dict[str, Any]:
    """One sample of ``pid``'s counters.

    Raises:
        FileNotFoundError: If the process has gone.
    """
    epoch = time.time() if now is None else now
    return {
        "utc": _utc(epoch),
        "epoch": round(epoch, EPOCH_DECIMALS),
        "pid": pid,
        "loadavg": [round(x, LOADAVG_DECIMALS) for x in os.getloadavg()],
        "status_kib": read_status(pid, proc_root=proc_root),
        "smaps_rollup_kib": read_smaps_rollup(pid, proc_root=proc_root),
        "io": read_io(pid, proc_root=proc_root),
        "cpu_s": read_cpu(pid, proc_root=proc_root).self_s,
        "fds": fd_count(pid, proc_root=proc_root),
    }


@dataclass(frozen=True)
class ProcessExited:
    """``pid`` had exited by the time of the sample at ``epoch``: the run's last line."""

    pid: int
    epoch: float

    def to_line(self) -> dict[str, Any]:
        """The ``"exited": true`` line that ends the output file."""
        return {"utc": _utc(self.epoch), "pid": self.pid, "exited": True}


def _append(out: Path, line: dict[str, Any]) -> None:
    with out.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def read_or_exit(pid: int, *, proc_root: Path, now: float) -> dict[str, Any] | ProcessExited:
    """One sample of ``pid``, or :class:`ProcessExited` when it exited before or during it.

    Any other failure to read ``/proc`` raises: only a process that has gone is an answer.
    """
    try:
        return sample(pid, proc_root=proc_root, now=now)
    except (FileNotFoundError, ProcessLookupError):
        return ProcessExited(pid=pid, epoch=now)


def run(
    out: Path,
    pid: int,
    *,
    interval: float,
    duration: float,
    proc_root: Path = PROC_ROOT,
    monotonic: Callable[[], float] = time.monotonic,
    wall: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Append samples to ``out`` until ``duration`` runs out or the process exits.

    Returns the number of lines written. Another sample is taken only when a whole
    ``interval`` still fits before the deadline.

    Raises:
        ValueError: If ``interval`` or ``duration`` is not positive.
    """
    if interval <= 0 or duration <= 0:
        raise ValueError(f"interval and duration must be positive, got {interval}, {duration}")
    out.parent.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + duration
    count = 0
    while True:
        read = read_or_exit(pid, proc_root=proc_root, now=wall())
        if isinstance(read, ProcessExited):
            _append(out, read.to_line())
            return count + 1
        _append(out, read)
        count += 1
        if deadline - monotonic() < interval:
            return count
        sleep(interval)


def default_pid_file(project: Path, hostname: str) -> Path:
    """The installed daemon's pid file for ``project`` on this host."""
    return project / "untracked" / f"daemon{host_suffix(hostname)}.pid"


def resolve_pid(pid: int | None, pid_file: Path | None, default: Path) -> int:
    """The PID to sample: ``pid`` if given, else the one in ``pid_file`` or ``default``.

    Raises:
        ValueError: If the pid file does not hold a number.
    """
    if pid is not None:
        return pid
    path = pid_file or default
    text = path.read_text(encoding="ascii").strip()
    if not text.isdigit():
        raise ValueError(f"{path} does not hold a PID: {text!r}")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sample a daemon's RSS, PSS and I/O counters read-only."
    )
    parser.add_argument("out", type=Path, help="JSON-lines file to append to")
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--pid-file", type=Path, default=None)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S)
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION_S)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parser().parse_args(argv)
    default: Path | None = None
    if args.pid is None and args.pid_file is None:
        default = default_pid_file(main_checkout(Path.cwd()), default_hostname())
    pid = resolve_pid(args.pid, args.pid_file, default or Path(os.devnull))
    count = run(args.out, pid, interval=args.interval, duration=args.duration)
    print(f"wrote {count} samples to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
