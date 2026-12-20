#!/usr/bin/env python3
"""Plan 00658 Task 1.3: sample a running daemon's memory and I/O counters, read-only.

Usage:
  rss_sampler.py <out.jsonl> [--pid PID | --pid-file PATH] [--interval SECONDS] [--duration SECONDS]

Appends one JSON line per interval to <out.jsonl>: wall time (UTC ISO and epoch), the 1/5/15-minute
load average, the daemon's VmRSS, VmHWM, RssAnon, RssFile, VmSwap and thread count from
/proc/<pid>/status, Rss, Pss, Pss_Anon, Anonymous and Private_Dirty from /proc/<pid>/smaps_rollup,
the /proc/<pid>/io counters, user+system CPU seconds from /proc/<pid>/stat, and the open fd count.

It only READS /proc. It never signals, connects to or reconfigures the daemon, and it does not
touch clear_refs, so VmHWM is the daemon's own lifetime peak. Without --pid it reads the PID from
--pid-file (default: /workspace/untracked/daemon-<hostname>.pid, the installed daemon's). It
stops after --duration seconds (default 3600) or when the process exits, writing a final line
with "exited": true in the latter case.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

STATUS_KEYS = ("VmRSS", "VmHWM", "RssAnon", "RssFile", "VmSwap", "Threads")
SMAPS_KEYS = ("Rss", "Pss", "Pss_Anon", "Anonymous", "Private_Dirty")
IO_KEYS = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes", "cancelled_write_bytes")
TICK = os.sysconf("SC_CLK_TCK")


def _keyed(path: Path, keys: tuple[str, ...], skip: int = 0) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in path.read_text(encoding="ascii").splitlines()[skip:]:
        key, _, value = line.partition(":")
        if key in keys:
            out[key] = int(value.split()[0])
    return out


def sample(pid: int) -> dict[str, Any]:
    proc = Path(f"/proc/{pid}")
    stat = (proc / "stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
    now = time.time()
    return {
        "utc": datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
        "epoch": round(now, 3),
        "pid": pid,
        "loadavg": [round(x, 2) for x in os.getloadavg()],
        "status_kib": _keyed(proc / "status", STATUS_KEYS),
        "smaps_rollup_kib": _keyed(proc / "smaps_rollup", SMAPS_KEYS, skip=1),
        "io": _keyed(proc / "io", IO_KEYS),
        "cpu_s": (int(stat[11]) + int(stat[12])) / TICK,
        "fds": sum(1 for _ in (proc / "fd").iterdir()),
    }


def default_pid_file() -> Path:
    host = (os.environ.get("HOSTNAME") or socket.gethostname()).replace(" ", "-").lower()
    return Path(f"/workspace/untracked/daemon-{host}.pid")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Sample a daemon's RSS, PSS and I/O counters read-only."
    )
    ap.add_argument("out", type=Path)
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--pid-file", type=Path, default=None)
    ap.add_argument("--interval", type=float, default=3600.0)
    ap.add_argument("--duration", type=float, default=3600.0)
    args = ap.parse_args()
    pid = (
        args.pid
        if args.pid is not None
        else int((args.pid_file or default_pid_file()).read_text(encoding="ascii").strip())
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.duration
    count = 0
    while True:
        try:
            line = sample(pid)
        except (FileNotFoundError, ProcessLookupError):
            line = {
                "utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "pid": pid,
                "exited": True,
            }
        with args.out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
        count += 1
        if line.get("exited"):
            break
        remaining = deadline - time.monotonic()
        if remaining < args.interval:
            break
        time.sleep(args.interval)
    print(f"wrote {count} samples to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
