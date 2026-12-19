#!/usr/bin/env python3
"""Plan 00658 Tasks 1.2 and 1.6: a checked per-call run against an ISOLATED daemon.

Usage:
  percall_bench.py <project> <out_dir> --src <src_dir> [--rounds N] [--warmup N] [--paths socket,relay,forwarder]
                   [--runtime-dir DIR]

Starts its own daemon for <project> (a git checkout of the tree under test, e.g. a `git archive`
of main committed into a throwaway repo) with <src_dir> first on PYTHONPATH, waits for it to
settle, measures, and stops it. It never talks to any other daemon's socket.

Payloads, each a PreToolUse envelope with the fields Claude Code sends (session_id,
transcript_path to a real-shaped JSONL transcript, cwd, permission_mode, hook_event_name,
tool_name, tool_input, tool_use_id): Read, Edit, Bash, a 16 KB Write (the content of
scripts/perf/payloads/write16k.json), and a `git reset --hard` deny control proving the chain
ran. Each round sends every payload once, rotating the order, through each path.

Per call, read from /proc of the daemon around the request:
  wall       client time from connect (or spawn) to EOF;
  server CPU utime+stime of the whole process from /proc/<pid>/stat. Its resolution is one clock
             tick (10 ms), so only its MEAN over many calls is meaningful; p50/p90 of it are not.
             Each request runs in a worker thread that exits before the call returns, so the
             per-thread schedstat sum (kept as surviving_threads_cpu_ms) misses the handler work;
             it shows only the event-loop thread's share;
  peak RSS   VmHWM after the call minus VmRSS before it, with VmHWM reset per call through
             /proc/<pid>/clear_refs (value 5; this is our own daemon, not the live one);
  disk I/O   read_bytes / write_bytes / rchar / wchar deltas from /proc/<pid>/io.
Every response is parsed and its decision compared with the expected one; the run is marked
valid only when every response is well-formed JSON and matches.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load_sibling(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pb = _load_sibling("phase1_bench")

ALLOW = {"allow-empty", "allow-context", "allow"}
EXPECTED = {
    "read": ALLOW,
    "edit": ALLOW,
    "bash": ALLOW,
    "write16k": ALLOW,
    "deny_control": {"deny"},
}


def sched_ns(pid: int) -> int:
    total = 0
    for task in Path(f"/proc/{pid}/task").iterdir():
        try:
            total += int((task / "schedstat").read_text(encoding="ascii").split()[0])
        except FileNotFoundError:
            continue  # the thread exited between listdir and the read; it holds no more CPU to count
    return total


def payloads(project: Path, transcript: Path, write16k_src: Path) -> dict[str, bytes]:
    chain = str(project / "src/claude_code_hooks_daemon/core/chain.py")
    content = json.loads(write16k_src.read_text(encoding="utf-8"))["hook_input"]["tool_input"][
        "content"
    ]
    tools = {
        "read": ("Read", {"file_path": str(project / "README.md")}),
        "edit": (
            "Edit",
            {
                "file_path": chain,
                "old_string": "from __future__ import annotations\n",
                "new_string": "from __future__ import annotations  \n",
                "replace_all": False,
            },
        ),
        "bash": (
            "Bash",
            {"command": "git status --short", "description": "Show working tree status"},
        ),
        "write16k": (
            "Write",
            {
                "file_path": str(project / "untracked/scratch/perf-hotpath/bench_target.py"),
                "content": content,
            },
        ),
        "deny_control": (
            "Bash",
            {"command": "git reset --hard HEAD~1", "description": "Discard last commit"},
        ),
    }
    return {
        k: pb._encode(project, transcript, tool, ti, i)
        for i, (k, (tool, ti)) in enumerate(tools.items())
    }


def check(kind: str, raw: bytes) -> tuple[bool, str, str]:
    verdict = pb.classify(raw)
    if verdict == "unparseable":
        return False, verdict, "unparseable JSON"
    ok = verdict in EXPECTED[kind]
    if ok and kind == "deny_control":
        ok = b"R-GIT-RESET-HARD" in raw
    doc = json.loads(raw or b"{}")
    if (
        doc
        and "hookSpecificOutput" in doc
        and doc["hookSpecificOutput"].get("hookEventName") != "PreToolUse"
    ):
        return False, verdict, "hookEventName is not PreToolUse"
    return ok, verdict, "" if ok else f"unexpected {verdict}"


def one_call(pid: int, send: Any, body: bytes) -> tuple[dict[str, float], bytes]:
    rss0 = pb.status(pid)["VmRSS"]
    Path(f"/proc/{pid}/clear_refs").write_text("5", encoding="ascii")
    io0, cpu0, live0 = pb.io(pid), pb.cpu_s(pid)["self"], sched_ns(pid)
    wall, raw, ru = send(body)
    live1, cpu1, io1, st = sched_ns(pid), pb.cpu_s(pid)["self"], pb.io(pid), pb.status(pid)
    row = {
        "wall_ms": wall,
        "server_cpu_ms": (cpu1 - cpu0) * 1000,
        "surviving_threads_cpu_ms": (live1 - live0) / 1e6,
        "peak_rss_delta_kib": st["VmHWM"] - rss0,
        "rss_after_delta_kib": st["VmRSS"] - rss0,
    }
    for k in ("read_bytes", "write_bytes", "rchar", "wchar"):
        row[k] = io1[k] - io0[k]
    for k, v in ru.items():
        row[f"client_{k}"] = v
    return row, raw


def summarise(rows: list[dict[str, float]]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for key in rows[0]:
        vals = [r[key] for r in rows]
        out[key] = {
            "p50": statistics.median(vals),
            "p90": pb.pct(vals, 90),
            "max": max(vals),
            "mean": statistics.fmean(vals),
        }
    return out


def start_daemon(project: Path) -> tuple[int, float]:
    """Start the daemon under test; the PID comes from its own `start` output (its PID file may
    live under /tmp when the project path is too long for a socket path)."""
    argv = [
        pb.PY,
        "-m",
        "claude_code_hooks_daemon.daemon.cli",
        "--project-root",
        str(project),
        "start",
    ]
    t0 = time.perf_counter()
    done = subprocess.run(
        argv, capture_output=True, text=True, check=False, start_new_session=True, timeout=120
    )
    wall = time.perf_counter() - t0
    print("START:", done.stdout.strip(), flush=True)
    found = re.search(r"PID: (\d+)", done.stdout)
    if found is None:
        raise RuntimeError(f"no PID in start output: {done.stdout!r} {done.stderr[-500:]!r}")
    return int(found.group(1)), wall


def wait_for_socket(sock: str, timeout_s: float = 120.0) -> float:
    t0 = time.perf_counter()
    while not Path(sock).is_socket():
        if time.perf_counter() - t0 > timeout_s:
            raise RuntimeError(f"per-event socket never appeared: {sock}")
        time.sleep(0.2)
    return time.perf_counter() - t0


def find_socket(project: Path) -> str:
    if os.environ.get("HOOKS_DAEMON_EVENTS_DIR"):
        return str(Path(os.environ["HOOKS_DAEMON_EVENTS_DIR"]) / "pre-tool-use.sock")
    events_dir = project / "untracked" / f"events{pb.host_suffix()}"
    location = project / "untracked" / f"events{pb.host_suffix()}.location"
    if not events_dir.is_dir() and location.is_file():
        events_dir = Path(location.read_text(encoding="utf-8").splitlines()[1])
    return str(events_dir / "pre-tool-use.sock")


def measure(
    pid: int, project: Path, bodies: dict[str, bytes], paths: list[str], rounds: int, warmup: int
) -> dict[str, Any]:
    sock = find_socket(project)
    forwarder = str(project / ".claude" / "hooks" / "pre-tool-use")
    env = dict(os.environ, HOOKS_DAEMON_RELAY_BINARY=pb.RELAY)
    relay_env = dict(env, HOOKS_DAEMON_RELAY_DAEMON_ROOT=str(project))
    senders = {
        "socket": lambda b: pb.via_socket(sock, b),
        "relay": lambda b: pb.via_process(
            [pb.RELAY, sock, "--fallback", forwarder, "--timeout-ms", "30000"], relay_env, b
        ),
        "forwarder": lambda b: pb.via_process(["bash", forwarder], env, b),
    }
    kinds = list(bodies)
    res: dict[str, Any] = {"socket": sock}
    rss_idle = pb.status(pid)["VmRSS"]
    Path(f"/proc/{pid}/clear_refs").write_text("5", encoding="ascii")
    for _ in range(warmup):
        for k in kinds:
            for p in paths:
                senders[p](bodies[k])
    after = pb.status(pid)
    res["after_warmup"] = {
        "status": after,
        "loadavg": os.getloadavg(),
        "rss_idle_kib": rss_idle,
        "warmup_peak_over_idle_kib": after["VmHWM"] - rss_idle,
        "warmup_rss_growth_kib": after["VmRSS"] - rss_idle,
    }
    rows: dict[str, dict[str, list[dict[str, float]]]] = {p: {k: [] for k in kinds} for p in paths}
    checks: dict[str, Any] = {
        "total": 0,
        "failed": 0,
        "verdicts": {},
        "failures": [],
        "samples": {},
    }
    loads = []
    for rnd in range(rounds):
        order = kinds[rnd % len(kinds) :] + kinds[: rnd % len(kinds)]
        for k in order:
            for j in range(len(paths)):
                p = paths[(rnd + j) % len(paths)]
                row, raw = one_call(pid, senders[p], bodies[k])
                rows[p][k].append(row)
                ok, verdict, why = check(k, raw)
                checks["total"] += 1
                tally = checks["verdicts"].setdefault(f"{p}/{k}", {})
                tally[verdict] = tally.get(verdict, 0) + 1
                checks["samples"].setdefault(k, raw.decode("utf-8", "replace")[:600])
                if not ok:
                    checks["failed"] += 1
                    checks["failures"].append(
                        {
                            "path": p,
                            "kind": k,
                            "why": why,
                            "raw": raw.decode("utf-8", "replace")[:300],
                        }
                    )
        loads.append(os.getloadavg()[0])
    res["checks"] = checks
    res["valid"] = checks["failed"] == 0
    res["load1_during"] = {"min": min(loads), "max": max(loads), "median": statistics.median(loads)}
    res["per_call"] = {p: {k: summarise(v) for k, v in by.items()} for p, by in rows.items()}
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=60)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--paths", default="socket")
    ap.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="private short dir for the daemon's socket and per-event sockets (needed when the project path is too long)",
    )
    args = ap.parse_args()
    project, out_dir, src = args.project.resolve(), args.out_dir.resolve(), args.src.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONPATH"] = str(src)
    if args.runtime_dir is not None:
        # The server derives its events dir from the legacy socket's parent, so pinning the socket
        # to a private short dir keeps every listener out of the shared /tmp fallback directory.
        args.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ["CLAUDE_HOOKS_SOCKET_PATH"] = str(args.runtime_dir / "daemon.sock")
        os.environ["HOOKS_DAEMON_EVENTS_DIR"] = str(args.runtime_dir / f"events{pb.host_suffix()}")
    transcript = out_dir / "transcript.jsonl"
    pb.make_transcript(transcript, project)
    bodies = payloads(project, transcript, project / "scripts/perf/payloads/write16k.json")
    paths = args.paths.split(",")
    res: dict[str, Any] = {"argv": sys.argv, "loadavg_start": os.getloadavg(), "src": str(src)}
    pid, res["start_cmd_wall_s"] = start_daemon(project)
    res["daemon_pid"] = pid
    try:
        res["socket_wait_s"] = wait_for_socket(find_socket(project))
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        res["daemon_pythonpath"] = [e.decode() for e in environ if e.startswith(b"PYTHONPATH=")]
        if res["daemon_pythonpath"] != [f"PYTHONPATH={src}"]:
            raise RuntimeError(f"daemon did not inherit PYTHONPATH: {res['daemon_pythonpath']}")
        res["settle"] = pb.settle(pid)
        res["startup_cpu_s"] = pb.cpu_s(pid)["self"]
        res["idle"] = {
            "status": pb.status(pid),
            "smaps_rollup": pb.smaps_rollup(pid),
            "io": pb.io(pid),
            "loadavg": os.getloadavg(),
        }
        res.update(measure(pid, project, bodies, paths, args.rounds, args.warmup))
        res["final"] = {
            "status": pb.status(pid),
            "smaps_rollup": pb.smaps_rollup(pid),
            "io": pb.io(pid),
        }
        for p in paths:
            for k in bodies:
                s = res["per_call"][p][k]
                print(
                    f"{p:9s} {k:12s} wall p50 {s['wall_ms']['p50']:7.2f} p90 {s['wall_ms']['p90']:7.2f}  "
                    f"cpu mean {s['server_cpu_ms']['mean']:7.2f}  "
                    f"peak+ p50 {s['peak_rss_delta_kib']['p50']:5.0f} max {s['peak_rss_delta_kib']['max']:5.0f} KiB  "
                    f"rb {s['read_bytes']['mean']:.0f} wb {s['write_bytes']['mean']:.0f}"
                )
        print(
            "valid:",
            res["valid"],
            "checks",
            res["checks"]["total"],
            "failed",
            res["checks"]["failed"],
            "verdicts",
            json.dumps(res["checks"]["verdicts"]),
        )
    finally:
        res["stop"] = pb.stop_daemon(project, pid)
        res["loadavg_end"] = os.getloadavg()
        (out_dir / "percall.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("STOP:", res["stop"], flush=True)
    return 0 if res.get("valid") else 1


if __name__ == "__main__":
    # Archival record of the round-2 run. Its start path can adopt a daemon that is already
    # running and then stop it, so it refuses to run; scripts/perf/percall_bench.py replaces it.
    raise SystemExit(
        "archival evidence script: run scripts/perf/percall_bench.py instead "
        "(it only ever stops a daemon it started itself)"
    )
