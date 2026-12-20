#!/usr/bin/env python3
"""Plan 00658 Phase 1: idle RSS, burst latency, RSS growth and disk I/O of an ISOLATED daemon.

Extends Plan 00659's forwarder_bench.py / live_bench.py. The daemon under test is started
against PROJECT (a worktree, not the shared /workspace daemon) and stopped at the end.

Three client paths, 500 PreToolUse events each per round, two rounds:
  forwarder : bash PROJECT/.claude/hooks/pre-tool-use  (the real hook entry; execs the relay)
  relay     : hooks-relay <events>/pre-tool-use.sock    (no bash hop)
  socket    : Python AF_UNIX client straight to the socket (no process spawn at all)

Per burst: client wall latency per event (p50/p95/p99/max), the child's rusage (maxrss,
CPU, block I/O) via wait4, the daemon's CPU (stat utime+stime, children cutime+cstime),
/proc/<pid>/io deltas, RSS before / peak (20 ms sampler) / after, and response checks.

Usage:
  phase1_bench.py <project> <out_dir> [--instrument CTL_DIR] [--events N] [--rounds R]
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

PY = "/workspace/untracked/venv-workspace-py313-ee75a947/bin/python"
RELAY = "/workspace/untracked/bin/hooks-relay"
HERE = Path(__file__).resolve().parent
IO_KEYS = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes", "cancelled_write_bytes")
TICK = os.sysconf("SC_CLK_TCK")
SESSION = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


# ---------------------------------------------------------------- /proc readers
def stat_fields(pid: int) -> list[str]:
    return Path(f"/proc/{pid}/stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()


def cpu_s(pid: int) -> dict[str, float]:
    f = stat_fields(pid)
    return {"self": (int(f[11]) + int(f[12])) / TICK, "children": (int(f[13]) + int(f[14])) / TICK}


def io(pid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in Path(f"/proc/{pid}/io").read_text(encoding="ascii").splitlines():
        key, _, value = line.partition(":")
        if key in IO_KEYS:
            out[key] = int(value)
    return out


def status(pid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
        key, _, value = line.partition(":")
        if key in ("VmRSS", "VmHWM", "RssAnon", "RssFile", "VmSwap", "Threads"):
            out[key] = int(value.split()[0])
    return out


def smaps_rollup(pid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="ascii").splitlines()[1:]:
        key, _, value = line.partition(":")
        if key in (
            "Rss",
            "Pss",
            "Private_Dirty",
            "Private_Clean",
            "Shared_Clean",
            "Anonymous",
            "Swap",
        ):
            out[key] = int(value.split()[0])
    return out


def fd_count(pid: int) -> int:
    return len(list(Path(f"/proc/{pid}/fd").iterdir()))


class RssSampler:
    def __init__(self, pid: int, interval: float = 0.02) -> None:
        self.pid, self.interval = pid, interval
        self.peak = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self.stop.is_set():
            self.peak = max(self.peak, status(self.pid)["VmRSS"])
            time.sleep(self.interval)

    def __enter__(self) -> RssSampler:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop.set()
        self.thread.join()


# ---------------------------------------------------------------- payloads
def make_transcript(path: Path, project: Path) -> None:
    lines = []
    for i in range(300):
        target = project / ("README.md" if i % 3 else "src/claude_code_hooks_daemon/core/chain.py")
        content = [
            {
                "type": "tool_use",
                "id": f"toolu_{i:06d}",
                "name": "Read",
                "input": {"file_path": str(target)},
            }
        ]
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "sessionId": SESSION,
                    "uuid": f"bench-entry-{i}",
                    "message": {"role": "assistant", "content": content},
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def payload_mix(project: Path, transcript: Path) -> list[tuple[str, bytes]]:
    chain = str(project / "src/claude_code_hooks_daemon/core/chain.py")
    edit = {
        "file_path": chain,
        "old_string": "from __future__ import annotations\n",
        "new_string": "from __future__ import annotations  \n",
    }
    tools: list[tuple[str, str, dict[str, Any]]] = [
        ("read_readme", "Read", {"file_path": str(project / "README.md")}),
        (
            "bash_git_status",
            "Bash",
            {"command": "git status --short", "description": "Show working tree status"},
        ),
        ("read_chain", "Read", {"file_path": chain}),
        (
            "bash_ls",
            "Bash",
            {
                "command": "ls -la src/claude_code_hooks_daemon/core",
                "description": "List core modules",
            },
        ),
        ("edit_chain", "Edit", edit),
        (
            "bash_git_log",
            "Bash",
            {"command": "git log --oneline -5", "description": "Show recent commits"},
        ),
        ("grep_src", "Grep", {"pattern": "def dispatch", "path": str(project / "src")}),
        (
            "bash_git_diff",
            "Bash",
            {"command": "git diff --stat", "description": "Show diff summary"},
        ),
        ("read_pyproject", "Read", {"file_path": str(project / "pyproject.toml")}),
        (
            "bash_cat",
            "Bash",
            {"command": "cat pyproject.toml", "description": "Show project config"},
        ),
    ]
    return [
        (name, _encode(project, transcript, tool, tool_input, i))
        for i, (name, tool, tool_input) in enumerate(tools)
    ]


def deny_payload(project: Path, transcript: Path) -> tuple[str, bytes]:
    cmd = {"command": "git reset --hard HEAD~1", "description": "Discard"}
    return ("bash_DENY_reset_hard", _encode(project, transcript, "Bash", cmd, 99))


def _encode(
    project: Path, transcript: Path, tool: str, tool_input: dict[str, Any], i: int
) -> bytes:
    return json.dumps(
        {
            "session_id": SESSION,
            "transcript_path": str(transcript),
            "cwd": str(project),
            "permission_mode": "bypassPermissions",
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": tool_input,
            "tool_use_id": f"toolu_bench_{i:04d}",
        }
    ).encode()


def schedule(
    mix: list[tuple[str, bytes]], deny: tuple[str, bytes], n: int
) -> list[tuple[str, bytes]]:
    """N events: the mix cycled, one deny every 25th event (4%)."""
    return [deny if (k % 25) == 24 else mix[k % len(mix)] for k in range(n)]


# ---------------------------------------------------------------- client paths
def via_socket(sock_path: str, body: bytes) -> tuple[float, bytes, dict[str, float]]:
    start = time.perf_counter()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(sock_path)
        s.sendall(body)
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while chunk := s.recv(65536):
            chunks.append(chunk)
    return (time.perf_counter() - start) * 1000, b"".join(chunks), {}


def via_process(
    argv: list[str], env: dict[str, str], body: bytes
) -> tuple[float, bytes, dict[str, float]]:
    start = time.perf_counter()
    proc = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
    )
    if proc.stdin is None or proc.stdout is None or proc.stderr is None:
        raise RuntimeError("pipes missing")
    proc.stdin.write(body)
    proc.stdin.close()
    out = proc.stdout.read()
    err = proc.stderr.read()
    _, status_code, ru = os.wait4(proc.pid, 0)
    wall = (time.perf_counter() - start) * 1000
    proc.returncode = os.waitstatus_to_exitcode(status_code)
    if err.strip():
        sys.stderr.write(f"child stderr: {err[:300]!r}\n")
    return (
        wall,
        out,
        {
            "maxrss_kib": ru.ru_maxrss,
            "cpu_ms": (ru.ru_utime + ru.ru_stime) * 1000,
            "inblock": ru.ru_inblock,
            "oublock": ru.ru_oublock,
        },
    )


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    rank = int(-(-p * len(ordered) // 100))
    return ordered[min(len(ordered), max(1, rank)) - 1]


def classify(raw: bytes) -> str:
    try:
        doc = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return "unparseable"
    hso = doc.get("hookSpecificOutput") or {}
    decision = hso.get("permissionDecision") or doc.get("decision")
    return str(decision or ("allow-empty" if not doc else "allow-context"))


def burst(name: str, events: list[tuple[str, bytes]], send: Any, pid: int) -> dict[str, Any]:
    walls: list[float] = []
    child: dict[str, list[float]] = {}
    outcomes: dict[str, dict[str, int]] = {}
    per_kind: dict[str, list[float]] = {}
    sample_response: dict[str, str] = {}
    rss_before = status(pid)
    io_before, cpu_before, fds_before = io(pid), cpu_s(pid), fd_count(pid)
    t0 = time.perf_counter()
    with RssSampler(pid) as sampler:
        for kind, body in events:
            wall, raw, ru = send(body)
            walls.append(wall)
            per_kind.setdefault(kind, []).append(wall)
            for key, value in ru.items():
                child.setdefault(key, []).append(value)
            verdict = classify(raw)
            outcomes.setdefault(kind, {}).setdefault(verdict, 0)
            outcomes[kind][verdict] += 1
            sample_response.setdefault(kind, raw.decode("utf-8", "replace")[:400])
    elapsed = time.perf_counter() - t0
    io_after, cpu_after, rss_after = io(pid), cpu_s(pid), status(pid)
    n = len(events)
    return {
        "path": name,
        "events": n,
        "elapsed_s": elapsed,
        "loadavg_end": os.getloadavg(),
        "latency_ms": {
            "p50": statistics.median(walls),
            "p95": pct(walls, 95),
            "p99": pct(walls, 99),
            "max": max(walls),
            "mean": statistics.fmean(walls),
        },
        "latency_p50_by_kind_ms": {k: statistics.median(v) for k, v in per_kind.items()},
        "client_child": {
            k: {"p50": statistics.median(v), "max": max(v), "sum": sum(v)} for k, v in child.items()
        },
        "daemon_cpu_ms_per_event": (cpu_after["self"] - cpu_before["self"]) * 1000 / n,
        "daemon_children_cpu_ms_total": (cpu_after["children"] - cpu_before["children"]) * 1000,
        "daemon_io_per_event": {k: (io_after[k] - io_before[k]) / n for k in IO_KEYS},
        "daemon_io_total": {k: io_after[k] - io_before[k] for k in IO_KEYS},
        "rss_kib": {
            "before": rss_before["VmRSS"],
            "peak": max(sampler.peak, rss_after["VmRSS"]),
            "after": rss_after["VmRSS"],
        },
        "threads_after": rss_after["Threads"],
        "fds": {"before": fds_before, "after": fd_count(pid)},
        "outcomes": outcomes,
        "sample_response": sample_response,
    }


def interleaved(
    events: list[tuple[str, bytes]], senders: dict[str, Any], paths: list[str], pid: int
) -> dict[str, Any]:
    """Every event sent once through each path, rotating, so host-load drift hits all paths alike."""
    walls: dict[str, list[float]] = {p: [] for p in paths}
    cpu_before = cpu_s(pid)["self"]
    for k, (_, body) in enumerate(events):
        for j in range(len(paths)):
            name = paths[(k + j) % len(paths)]
            walls[name].append(senders[name](body)[0])
    n = len(events) * len(paths)
    return {
        "events_per_path": len(events),
        "loadavg_end": os.getloadavg(),
        "daemon_cpu_ms_per_event": (cpu_s(pid)["self"] - cpu_before) * 1000 / n,
        "latency_ms": {
            p: {
                "p50": statistics.median(w),
                "p95": pct(w, 95),
                "p99": pct(w, 99),
                "max": max(w),
                "mean": statistics.fmean(w),
            }
            for p, w in walls.items()
        },
    }


# ---------------------------------------------------------------- daemon lifecycle
def host_suffix() -> str:
    return "-" + (os.environ.get("HOSTNAME") or socket.gethostname()).replace(" ", "-").lower()


def start_daemon(project: Path, instrument: Path | None) -> tuple[int, float]:
    if instrument is None:
        argv = [
            PY,
            "-m",
            "claude_code_hooks_daemon.daemon.cli",
            "--project-root",
            str(project),
            "start",
        ]
    else:
        argv = [
            PY,
            str(HERE / "instrumented_start.py"),
            str(instrument),
            "--project-root",
            str(project),
            "start",
        ]
    print("START:", " ".join(argv), flush=True)
    t0 = time.perf_counter()
    done = subprocess.run(
        argv, capture_output=True, text=True, check=False, start_new_session=True, timeout=120
    )
    print(done.stdout, done.stderr, flush=True)
    pid_file = project / "untracked" / f"daemon{host_suffix()}.pid"
    pid = int(pid_file.read_text(encoding="ascii").strip())
    return pid, time.perf_counter() - t0


def settle(pid: int, max_s: float = 240.0) -> dict[str, Any]:
    """Wait until RSS moves < 0.5% and CPU < 2 ticks over 10 consecutive 1 s samples."""
    t0 = time.perf_counter()
    samples: list[tuple[float, int, float]] = []
    stable = 0
    prev_rss, prev_cpu = status(pid)["VmRSS"], cpu_s(pid)["self"]
    while time.perf_counter() - t0 < max_s:
        time.sleep(1.0)
        rss, cpu = status(pid)["VmRSS"], cpu_s(pid)["self"]
        samples.append((round(time.perf_counter() - t0, 1), rss, cpu))
        quiet = abs(rss - prev_rss) <= prev_rss * 0.005 and cpu - prev_cpu < 2.5 / TICK
        stable = stable + 1 if quiet else 0
        prev_rss, prev_cpu = rss, cpu
        if stable >= 10:
            break
    return {
        "settled_after_s": time.perf_counter() - t0,
        "stable": stable >= 10,
        "samples": samples[-15:],
    }


def stop_daemon(project: Path, pid: int) -> dict[str, Any]:
    pgid = int(stat_fields(pid)[2])
    done = subprocess.run(
        [PY, "-m", "claude_code_hooks_daemon.daemon.cli", "--project-root", str(project), "stop"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    for _ in range(50):
        if not Path(f"/proc/{pid}").exists():
            break
        time.sleep(0.2)
    alive = Path(f"/proc/{pid}").exists()
    if alive:
        os.killpg(pgid, signal.SIGTERM)
        time.sleep(2)
    return {
        "stop_stdout": done.stdout.strip(),
        "pgid": pgid,
        "needed_killpg": alive,
        "gone": not Path(f"/proc/{pid}").exists(),
    }


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--instrument", type=Path, default=None)
    ap.add_argument("--events", type=int, default=500)
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--paths", default="forwarder,relay,socket")
    ap.add_argument("--tail-s", type=float, default=60.0)
    ap.add_argument("--interleave", action="store_true")
    args = ap.parse_args()
    project, out_dir = args.project.resolve(), args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    transcript = out_dir / "transcript.jsonl"
    make_transcript(transcript, project)
    events = schedule(
        payload_mix(project, transcript), deny_payload(project, transcript), args.events
    )

    results: dict[str, Any] = {
        "argv": sys.argv,
        "loadavg_start": os.getloadavg(),
        "events_per_burst": args.events,
    }
    pid, start_wall = start_daemon(project, args.instrument)
    results["daemon_pid"], results["start_cmd_wall_s"] = pid, start_wall
    try:
        results["settle"] = settle(pid)
        results["startup_cpu_s"] = cpu_s(pid)["self"]
        results["idle"] = {
            "status": status(pid),
            "smaps_rollup": smaps_rollup(pid),
            "fds": fd_count(pid),
            "loadavg": os.getloadavg(),
        }
        events_dir = project / "untracked" / f"events{host_suffix()}"
        location = project / "untracked" / f"events{host_suffix()}.location"
        if not events_dir.is_dir() and location.is_file():
            events_dir = Path(location.read_text(encoding="utf-8").splitlines()[1])
        results["events_dir"] = str(events_dir)
        sock = str(events_dir / "pre-tool-use.sock")
        forwarder = str(project / ".claude" / "hooks" / "pre-tool-use")
        env = dict(os.environ, HOOKS_DAEMON_RELAY_BINARY=RELAY)
        relay_env = dict(env, HOOKS_DAEMON_RELAY_DAEMON_ROOT=str(project))
        senders = {
            "forwarder": lambda b: via_process(["bash", forwarder], env, b),
            "relay": lambda b: via_process(
                [RELAY, sock, "--fallback", forwarder, "--timeout-ms", "30000"], relay_env, b
            ),
            "socket": lambda b: via_socket(sock, b),
        }
        floor = [via_process(["bash", "-c", "true"], env, b"") for _ in range(100)]
        results["bash_true_floor_ms"] = {
            "p50": statistics.median([f[0] for f in floor]),
            "maxrss_kib": floor[0][2]["maxrss_kib"],
        }
        if args.instrument:
            (args.instrument / "dump").touch()
            time.sleep(0.5)
            (args.instrument / "start").touch()
        results["bursts"] = []
        for rnd in range(args.rounds):
            for name in args.paths.split(","):
                row = burst(name, events, senders[name], pid)
                row["round"] = rnd + 1
                results["bursts"].append(row)
                summary = {
                    k: row[k]
                    for k in ("path", "round", "latency_ms", "rss_kib", "daemon_cpu_ms_per_event")
                }
                print(json.dumps(summary), flush=True)
                if args.instrument:
                    (args.instrument / "dump").touch()
                    time.sleep(0.5)
        if args.instrument:
            (args.instrument / "start").unlink()
        if args.interleave:
            results["interleaved"] = interleaved(events, senders, args.paths.split(","), pid)
            print(json.dumps(results["interleaved"]), flush=True)
            results["after_interleaved"] = status(pid)
        tail = []
        for _ in range(int(args.tail_s // 5)):
            time.sleep(5)
            tail.append(status(pid)["VmRSS"])
        results["tail_rss_kib_every_5s"] = tail
        results["final"] = {"status": status(pid), "smaps_rollup": smaps_rollup(pid)}
    finally:
        results["stop"] = stop_daemon(project, pid)
        results["loadavg_end"] = os.getloadavg()
        (out_dir / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print("STOP:", results["stop"], flush=True)
    return 0


if __name__ == "__main__":
    # Archival record of the round-1 run. It takes a PID from the pid file and can signal a
    # daemon it did not start, so it refuses to run; scripts/perf/percall_bench.py replaces it.
    raise SystemExit(
        "archival evidence script: run scripts/perf/percall_bench.py instead "
        "(it only ever stops a daemon it started itself)"
    )
