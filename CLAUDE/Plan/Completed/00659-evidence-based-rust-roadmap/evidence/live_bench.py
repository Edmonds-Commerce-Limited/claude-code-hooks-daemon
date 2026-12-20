#!/usr/bin/env python3
"""Per-tool-call resource use of the LIVE daemon, through the relay directly (no forwarder).

For each standard payload (scripts/perf/payloads, ${PROJECT} substituted), sends N requests
through hooks-relay and reads the daemon's own counters around the batch: CPU (utime+stime
from its stat file, so 10 ms ticks; divided by N), I/O (its io file), RSS and VmHWM. Wall
time is per request. Payloads are judged, never executed; the session id is a dummy.

Usage: live_bench.py <project_root> <events_dir> <daemon_pid> <out.json> [N]
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

IO_KEYS = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes")
TICK = os.sysconf("SC_CLK_TCK")
SOCKETS = {"PreToolUse": "pre-tool-use.sock", "PostToolUse": "post-tool-use.sock"}


def daemon_cpu_s(proc: Path) -> float:
    fields = (proc / "stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICK


def daemon_io(proc: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in (proc / "io").read_text(encoding="ascii").splitlines():
        key, _, value = line.partition(":")
        if key in IO_KEYS:
            values[key] = int(value)
    return values


def status_kib(proc: Path, field: str) -> int:
    for line in (proc / "status").read_text(encoding="ascii").splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1])
    raise KeyError(field)


def measure(
    argv: list[str], body: bytes, env: dict[str, str], proc: Path, rounds: int
) -> dict[str, float]:
    for _ in range(3):
        subprocess.run(argv, input=body, env=env, capture_output=True, check=False)
    walls: list[float] = []
    cpu_before, io_before = daemon_cpu_s(proc), daemon_io(proc)
    for _ in range(rounds):
        start = time.perf_counter()
        subprocess.run(argv, input=body, env=env, capture_output=True, check=False)
        walls.append((time.perf_counter() - start) * 1000)
    cpu_after, io_after = daemon_cpu_s(proc), daemon_io(proc)
    row: dict[str, float] = {
        "wall_p50_ms": statistics.median(walls),
        "daemon_cpu_ms_per_call": (cpu_after - cpu_before) * 1000 / rounds,
        "rss_kib_after": float(status_kib(proc, "VmRSS")),
    }
    for key in IO_KEYS:
        row[f"daemon_{key}_per_call"] = (io_after[key] - io_before[key]) / rounds
    return row


def main() -> int:
    root, events = Path(sys.argv[1]), Path(sys.argv[2])
    proc = Path("/proc") / sys.argv[3]
    out = Path(sys.argv[4])
    rounds = int(sys.argv[5]) if len(sys.argv) > 5 else 60
    relay = root / "untracked" / "bin" / "hooks-relay"
    env = dict(os.environ, HOOKS_DAEMON_RELAY_DAEMON_ROOT=str(root))
    start_load = os.getloadavg()
    start_rss = status_kib(proc, "VmRSS")
    start_hwm = status_kib(proc, "VmHWM")
    rows: dict[str, dict[str, float]] = {}
    for payload_file in sorted((root / "scripts" / "perf" / "payloads").glob("*.json")):
        text = payload_file.read_text(encoding="utf-8").replace("${PROJECT}", str(root))
        payload = json.loads(text)
        payload["session_id"] = "w9-live-bench"
        event = str(payload.get("hook_event_name", "PreToolUse"))
        argv = [
            str(relay),
            str(events / SOCKETS[event]),
            "--fallback",
            "/bin/false",
            "--timeout-ms",
            "30000",
        ]
        rows[payload_file.stem] = measure(argv, json.dumps(payload).encode(), env, proc, rounds)
    results = {
        "loadavg": start_load,
        "loadavg_end": os.getloadavg(),
        "rss_kib_start": start_rss,
        "hwm_kib_start": start_hwm,
        "hwm_kib_end": status_kib(proc, "VmHWM"),
        "rounds": rounds,
        "payloads": rows,
    }
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
