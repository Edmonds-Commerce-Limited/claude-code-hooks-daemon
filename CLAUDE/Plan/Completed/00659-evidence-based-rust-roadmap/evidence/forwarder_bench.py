#!/usr/bin/env python3
"""Stage 1 evidence: the bash forwarder against the relay called directly, on the live daemon.

Each variant runs N times with the same harmless Read payload on stdin. Reports the median
and p90 wall time, and the median CPU of the child process tree (RUSAGE_CHILDREN delta).

Usage: forwarder_bench.py <project_root> <events_dir> <out.json> [N]
"""

from __future__ import annotations

import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path


def child_cpu() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run(argv: list[str], stdin: bytes, env: dict[str, str], rounds: int) -> dict[str, float]:
    walls: list[float] = []
    cpus: list[float] = []
    for _ in range(3):
        subprocess.run(argv, input=stdin, env=env, capture_output=True, check=False)
    for _ in range(rounds):
        cpu_before = child_cpu()
        wall_before = time.perf_counter()
        subprocess.run(argv, input=stdin, env=env, capture_output=True, check=False)
        walls.append((time.perf_counter() - wall_before) * 1000)
        cpus.append((child_cpu() - cpu_before) * 1000)
    walls.sort()
    return {
        "wall_p50_ms": statistics.median(walls),
        "wall_p90_ms": walls[int(len(walls) * 0.9) - 1],
        "child_cpu_p50_ms": statistics.median(cpus),
    }


def main() -> int:
    root = Path(sys.argv[1])
    events = Path(sys.argv[2])
    out = Path(sys.argv[3])
    rounds = int(sys.argv[4]) if len(sys.argv) > 4 else 50
    payload = json.dumps(
        {
            "session_id": "w9-forwarder-bench",
            "transcript_path": "",
            "cwd": str(root),
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": str(root / "README.md")},
        }
    ).encode()
    env = dict(os.environ)
    forwarder = root / ".claude" / "hooks" / "pre-tool-use"
    relay = root / "untracked" / "bin" / "hooks-relay"
    relay_env = dict(env, HOOKS_DAEMON_RELAY_DAEMON_ROOT=str(root))
    results = {
        "loadavg": os.getloadavg(),
        "rounds": rounds,
        "bash_true_floor": run(["bash", "-c", "true"], b"", env, rounds),
        "forwarder_then_relay": run(["bash", str(forwarder)], payload, env, rounds),
        "relay_direct": run(
            [
                str(relay),
                str(events / "pre-tool-use.sock"),
                "--fallback",
                str(forwarder),
                "--timeout-ms",
                "30000",
            ],
            payload,
            relay_env,
            rounds,
        ),
        "loadavg_end": os.getloadavg(),
    }
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
