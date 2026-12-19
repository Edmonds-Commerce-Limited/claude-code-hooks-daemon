#!/usr/bin/env python3
"""Per-tool-call and per-handler resource use: CPU, subprocess CPU, memory and disk I/O.

W9 evidence for the Rust roadmap. Reuses scripts/perf/hot_path_bench.py (Plan 00652) to
build an in-process controller the way daemon start-up builds it, then wraps every
PreToolUse/PostToolUse handler's matches() and handle() with:

- thread CPU (time.thread_time): the handler runs in the bounded dispatch thread;
- child CPU and child count (RUSAGE_CHILDREN delta, a Popen counter): git, teamchat, gh;
- disk I/O of the calling thread (the task's io file: rchar, wchar, syscr, syscw,
  read_bytes, write_bytes);
- in a separate pass, peak Python allocation per handler (tracemalloc.reset_peak).

Per request: process CPU, wall, RSS before, VmHWM after a clear_refs reset (peak RSS
during the call), and the process's own io delta.

Usage: resource_bench.py <project> <out.json> [--rounds N]
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import statistics
import subprocess
import sys
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any

IO_KEYS = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes")
WATCHED = ("matches", "handle")
EVENTS = ("PreToolUse", "PostToolUse")
PROC = Path("/proc")


def process_dir() -> Path:
    return PROC / str(os.getpid())


def thread_io_file() -> Path:
    return process_dir() / "task" / str(threading.get_native_id()) / "io"


def read_io(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        key, _, value = line.partition(":")
        if key in IO_KEYS:
            values[key] = int(value)
    return values


def status_kib(field: str) -> int:
    for line in (process_dir() / "status").read_text(encoding="ascii").splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1])
    raise KeyError(field)


def reset_peak_rss() -> None:
    (process_dir() / "clear_refs").write_text("5", encoding="ascii")


def child_cpu() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


class Counters:
    """Per-handler sums for one request."""

    def __init__(self) -> None:
        self.spawned = 0
        self.rows: dict[str, dict[str, float]] = {}
        self.trace = False

    def add(self, name: str, key: str, value: float) -> None:
        row = self.rows.setdefault(name, {})
        row[key] = row.get(key, 0.0) + value


COUNTERS = Counters()
_ORIGINAL_POPEN_INIT = subprocess.Popen.__init__


def _counting_popen_init(self: Any, *args: Any, **kwargs: Any) -> None:
    COUNTERS.spawned += 1
    _ORIGINAL_POPEN_INIT(self, *args, **kwargs)


def wrap(method: Any) -> Any:
    def measured(handler: Any, *args: Any, **kwargs: Any) -> Any:
        name = handler.name
        if COUNTERS.trace:
            before, _ = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            try:
                return method(handler, *args, **kwargs)
            finally:
                _, peak = tracemalloc.get_traced_memory()
                COUNTERS.add(name, "peak_alloc_kib", max(0, peak - before) / 1024)
        io_file = thread_io_file()
        io_before = read_io(io_file)
        cpu_before = time.thread_time()
        child_before = child_cpu()
        spawned_before = COUNTERS.spawned
        try:
            return method(handler, *args, **kwargs)
        finally:
            COUNTERS.add(name, "cpu_ms", (time.thread_time() - cpu_before) * 1000)
            COUNTERS.add(name, "child_cpu_ms", (child_cpu() - child_before) * 1000)
            COUNTERS.add(name, "spawned", COUNTERS.spawned - spawned_before)
            io_after = read_io(io_file)
            for key in IO_KEYS:
                COUNTERS.add(name, key, io_after[key] - io_before[key])

    return measured


def install(controller: Any) -> None:
    classes: set[type] = set()
    for event, handlers in controller.get_router().get_all_handlers().items():
        if event in EVENTS:
            classes.update(type(handler) for handler in handlers)
    for cls in classes:
        for name in WATCHED:
            setattr(cls, name, wrap(getattr(cls, name)))


def median_rows(samples: list[dict[str, dict[str, float]]]) -> dict[str, dict[str, float]]:
    names = {name for sample in samples for name in sample}
    result: dict[str, dict[str, float]] = {}
    for name in names:
        keys = {key for sample in samples for key in sample.get(name, {})}
        result[name] = {
            key: statistics.median(sample.get(name, {}).get(key, 0.0) for sample in samples)
            for key in keys
        }
    return result


def measure(controller: Any, payload: dict[str, Any], rounds: int) -> dict[str, Any]:
    for _ in range(3):
        controller.process_request(json.loads(json.dumps(payload)))
    requests: list[dict[str, float]] = []
    handler_samples: list[dict[str, dict[str, float]]] = []
    process_io = process_dir() / "io"
    for _ in range(rounds):
        COUNTERS.rows = {}
        request = json.loads(json.dumps(payload))
        rss_before = status_kib("VmRSS")
        reset_peak_rss()
        io_before = read_io(process_io)
        child_before = child_cpu()
        cpu_before = time.process_time()
        wall_before = time.perf_counter()
        controller.process_request(request)
        sample: dict[str, float] = {
            "wall_ms": (time.perf_counter() - wall_before) * 1000,
            "cpu_ms": (time.process_time() - cpu_before) * 1000,
            "child_cpu_ms": (child_cpu() - child_before) * 1000,
            "rss_before_kib": rss_before,
            "peak_rss_kib": status_kib("VmHWM"),
        }
        for key, value in read_io(process_io).items():
            sample[f"proc_{key}"] = value - io_before[key]
        requests.append(sample)
        handler_samples.append(COUNTERS.rows)
    COUNTERS.trace = True
    tracemalloc.start()
    alloc_samples: list[dict[str, dict[str, float]]] = []
    for _ in range(max(3, rounds // 4)):
        COUNTERS.rows = {}
        controller.process_request(json.loads(json.dumps(payload)))
        alloc_samples.append(COUNTERS.rows)
    tracemalloc.stop()
    COUNTERS.trace = False
    handlers = median_rows(handler_samples)
    for name, row in median_rows(alloc_samples).items():
        handlers.setdefault(name, {}).update(row)
    return {
        "request": {key: statistics.median(r[key] for r in requests) for key in requests[0]},
        "request_max_peak_rss_kib": max(r["peak_rss_kib"] for r in requests),
        "handlers": handlers,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--rounds", type=int, default=20)
    args = parser.parse_args()
    sys.path.insert(0, str(args.project / "scripts" / "perf"))
    import hot_path_bench as bench

    subprocess.Popen.__init__ = _counting_popen_init
    rss_start = status_kib("VmRSS")
    build_cpu = time.process_time()
    controller = bench.build_controller(args.project)
    build_cpu = time.process_time() - build_cpu
    install(controller)
    payloads = bench.load_payloads(bench.DEFAULT_PAYLOAD_DIR, args.project)
    results: dict[str, Any] = {
        "python": sys.version.split()[0],
        "loadavg": os.getloadavg(),
        "rss_interpreter_kib": rss_start,
        "rss_after_build_kib": status_kib("VmRSS"),
        "build_cpu_s": build_cpu,
        "payloads": {},
    }
    try:
        for name, payload in payloads.items():
            results["payloads"][name] = measure(controller, payload, args.rounds)
    finally:
        bench.release_project()
    results["rss_end_kib"] = status_kib("VmRSS")
    results["loadavg_end"] = os.getloadavg()
    args.out.write_text(json.dumps(results, indent=1, sort_keys=True), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
