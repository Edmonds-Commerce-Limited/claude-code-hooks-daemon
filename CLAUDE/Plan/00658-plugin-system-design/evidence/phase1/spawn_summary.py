#!/usr/bin/env python3
"""Plan 00658 Task 1.4: reduce spawn_trace.py output to per-handler, per-payload rows.

Usage: spawn_summary.py TRACE.json [DAEMON.json]

For each (payload, handler): spawns on send 1 (cold) and on the later sends (median), the
commands run (git subcommand or program name), and the children's CPU and wall per send.
With DAEMON.json, the separate daemon's children-CPU delta per payload (send 1, later median).
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


def command_name(argv: list[str]) -> str:
    prog = Path(argv[0]).name
    if prog == "git":
        rest = argv[1:]
        while rest and rest[0] in ("-C", "-c"):
            rest = rest[2:]
        return f"git {rest[0]}" if rest else "git"
    return prog


def trace_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    per: dict[tuple[str, str], dict[int, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    sends: dict[str, set[int]] = defaultdict(set)
    for r in doc["results"]:
        sends[r["payload"]].add(r["send"])
        for s in r["spawns"]:
            per[(r["payload"], s["handler"])][r["send"]].append(s)
    rows = []
    for (payload, handler), by_send in sorted(per.items()):
        later = [by_send.get(n, []) for n in sorted(sends[payload]) if n > 1]
        cmds: dict[str, int] = defaultdict(int)
        for spawns in by_send.values():
            for s in spawns:
                cmds[command_name(s["argv"])] += 1
        first = by_send.get(1, [])
        rows.append(
            {
                "payload": payload,
                "handler": handler,
                "spawns_cold": len(first),
                "spawns_warm_median": statistics.median(len(x) for x in later) if later else None,
                "child_cpu_ms_cold": round(sum(s.get("child_cpu_ms", 0.0) for s in first), 1),
                "child_cpu_ms_warm_median": (
                    round(
                        statistics.median(
                            sum(s.get("child_cpu_ms", 0.0) for s in x) for x in later
                        ),
                        1,
                    )
                    if later
                    else None
                ),
                "child_wall_ms_cold": round(sum(s.get("wall_ms", 0.0) for s in first), 1),
                "commands": dict(sorted(cmds.items(), key=lambda kv: -kv[1])),
            }
        )
    return rows


def daemon_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in doc.get("rows", []):
        if "send" in r:
            by[r["payload"]].append(r)
    out = []
    for payload, rs in by.items():
        rs.sort(key=lambda r: r["send"])
        later = rs[1:]
        out.append(
            {
                "payload": payload,
                "children_cpu_ms_cold": rs[0]["children_cpu_ms"],
                "children_cpu_ms_warm_median": (
                    statistics.median(r["children_cpu_ms"] for r in later) if later else None
                ),
                "server_cpu_ms_cold": rs[0]["server_cpu_ms"],
                "server_cpu_ms_warm_median": (
                    statistics.median(r["server_cpu_ms"] for r in later) if later else None
                ),
                "wall_ms_cold": round(rs[0]["wall_ms"], 1),
                "wall_ms_warm_median": (
                    round(statistics.median(r["wall_ms"] for r in later), 1) if later else None
                ),
                "verdict": rs[0]["verdict"],
            }
        )
    return out


def main() -> int:
    trace = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result: dict[str, Any] = {"trace": trace_rows(trace)}
    if len(sys.argv) > 2:
        result["daemon"] = daemon_rows(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
