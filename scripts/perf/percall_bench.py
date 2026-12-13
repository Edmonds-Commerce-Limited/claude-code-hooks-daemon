#!/usr/bin/env python3
"""A checked per-call run against an ISOLATED daemon, and its budget (Plan 00658 Tasks 1.2, 1.7).

Subcommands:
    run    start a separate daemon for PROJECT, measure, stop it, write ``percall.json``
    check  compare a ``percall.json`` with ``CLAUDE/Performance/daemon-budget.json``;
           exit 1 when any of the four numbers (idle memory, per-call memory, per-call
           latency, disk I/O per call) is over budget

``run`` starts its own daemon for PROJECT (a git checkout of the tree under test, such as a
``git archive`` of main committed into a throwaway repository) with ``--src`` first on
``PYTHONPATH``, waits for it to settle, measures and stops it. It never talks to any other
daemon's socket. Use ``--runtime-dir`` (a short private directory) whenever the project path
is too long for an AF_UNIX socket path: the daemon then falls back to a SHARED ``/tmp``
directory for its per-event sockets, which other fallen-back daemons also use.

Payloads, each a PreToolUse envelope with the fields Claude Code sends (``session_id``,
``transcript_path`` to a real-shaped transcript, ``cwd``, ``permission_mode``,
``hook_event_name``, ``tool_name``, ``tool_input``, ``tool_use_id``): Read, Edit, Bash, a
16 KB Write (``scripts/perf/payloads/write16k.json``) and a ``git reset --hard`` deny
control proving the chain ran. Each round sends every payload once through each path
(``socket``: a Python client; ``relay``: ``hooks-relay`` called directly; ``forwarder``: the
bash hook command), rotating the order.

Per call, read from the daemon's ``/proc`` around the request: client wall time; the
process's CPU from ``stat`` (10 ms ticks, so only the MEAN over many calls means anything),
its children's CPU (``cutime + cstime``, any subprocess a handler ran and reaped); peak RSS as
VmHWM after the call minus VmRSS before it, with VmHWM reset through ``clear_refs`` (our own
daemon only); and the ``io`` deltas. Every response is parsed and its decision compared with
the expected one; the run is valid only when all of them match.

Usage:
    python scripts/perf/percall_bench.py run PROJECT OUT_DIR [--src DIR] [--rounds N]
        [--warmup N] [--paths socket,relay,forwarder] [--runtime-dir DIR] [--relay PATH]
    python scripts/perf/percall_bench.py check OUT_DIR/percall.json [--budget-file FILE]

The daemon runs on the interpreter running this script (``--python`` to change it), so no
per-worktree venv is assumed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

try:
    from perf_common import (
        TICK_HZ,
        classify_response,
        default_hostname,
        host_suffix,
        main_checkout,
        read_cpu,
        read_io,
        read_smaps_rollup,
        read_status,
        resolve_relay,
        summarise,
    )
except ModuleNotFoundError:
    # Loaded by file path (importlib in tests): prime this script's own directory so the
    # shared sibling module resolves, then import for real.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf_common import (
        TICK_HZ,
        classify_response,
        default_hostname,
        host_suffix,
        main_checkout,
        read_cpu,
        read_io,
        read_smaps_rollup,
        read_status,
        resolve_relay,
        summarise,
    )

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_BUDGET_FILE: Final[Path] = REPO_ROOT / "CLAUDE" / "Performance" / "daemon-budget.json"
WRITE16K_PAYLOAD: Final[Path] = Path("scripts") / "perf" / "payloads" / "write16k.json"
CLI_MODULE: Final[str] = "claude_code_hooks_daemon.daemon.cli"
SESSION: Final[str] = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
ALLOW: Final[frozenset[str]] = frozenset({"allow-empty", "allow-context", "allow"})
EXPECTED: Final[dict[str, frozenset[str]]] = {
    "read": ALLOW,
    "edit": ALLOW,
    "bash": ALLOW,
    "write16k": ALLOW,
    "deny_control": frozenset({"deny"}),
}
PAYLOAD_KINDS: Final[tuple[str, ...]] = tuple(EXPECTED)
CONTROL_RULE: Final[bytes] = b"R-GIT-RESET-HARD"
PATHS: Final[tuple[str, ...]] = ("socket", "relay", "forwarder")
IO_DELTAS: Final[tuple[str, ...]] = ("read_bytes", "write_bytes", "rchar", "wchar")
CLEAR_REFS_RESET_HWM: Final[str] = "5"
TRANSCRIPT_ENTRIES: Final[int] = 300
DEFAULT_ROUNDS: Final[int] = 60
DEFAULT_WARMUP: Final[int] = 5
START_TIMEOUT_S: Final[float] = 120.0
STOP_TIMEOUT_S: Final[float] = 60.0
SOCKET_WAIT_S: Final[float] = 120.0
SETTLE_MAX_S: Final[float] = 240.0
SETTLE_QUIET_SAMPLES: Final[int] = 10
SETTLE_RSS_FRACTION: Final[float] = 0.005
SETTLE_CPU_TICKS: Final[float] = 2.5
POLL_S: Final[float] = 0.2
STOP_POLLS: Final[int] = 50
KILL_GRACE_S: Final[float] = 2.0
RELAY_TIMEOUT_MS: Final[str] = "30000"
RECV_BYTES: Final[int] = 65536
MS: Final[float] = 1000.0
SAMPLE_CHARS: Final[int] = 600


@dataclass(frozen=True)
class Check:
    """The outcome of checking one response."""

    ok: bool
    verdict: str
    why: str


@dataclass(frozen=True)
class DaemonBudget:
    """The stored daemon budget (``daemon-budget.json``): the four Phase 1 numbers."""

    path: str
    idle_rss_kib: float
    per_call_peak_rss_kib: float
    measured_rss_growth_kib: float
    per_call_read_bytes: float
    per_call_write_bytes: float
    per_call_wall_p50_ms: dict[str, float]
    per_call_cpu_ms: dict[str, float]


# ---------------------------------------------------------------- decision logic
def check_response(kind: str, raw: bytes) -> Check:
    """Whether ``raw`` is the reply payload ``kind`` must get.

    Raises:
        KeyError: If ``kind`` is not a known payload.
    """
    expected = EXPECTED[kind]
    verdict = classify_response(raw)
    if verdict == "unparseable":
        return Check(False, verdict, "unparseable JSON")
    doc = json.loads(raw or b"{}")
    specific = doc.get("hookSpecificOutput")
    if isinstance(specific, dict) and specific.get("hookEventName") != "PreToolUse":
        return Check(False, verdict, "hookEventName is not PreToolUse")
    if verdict not in expected:
        return Check(False, verdict, f"unexpected {verdict}")
    if kind == "deny_control" and CONTROL_RULE not in raw:
        return Check(False, verdict, f"deny does not name {CONTROL_RULE.decode()}")
    return Check(True, verdict, "")


def parse_start_pid(stdout: str) -> int:
    """The daemon PID from ``start``'s output (its pid file may live under ``/tmp``).

    Raises:
        RuntimeError: If the output names no PID.
    """
    found = re.search(r"PID: (\d+)", stdout)
    if found is None:
        raise RuntimeError(f"no PID in start output: {stdout!r}")
    return int(found.group(1))


def is_quiet(*, prev_rss: int, rss: int, cpu_delta_s: float, tick_hz: int = TICK_HZ) -> bool:
    """One settle sample: RSS moved under 0.5% and CPU under 2.5 ticks."""
    return (
        abs(rss - prev_rss) <= prev_rss * SETTLE_RSS_FRACTION
        and cpu_delta_s < SETTLE_CPU_TICKS / tick_hz
    )


def build_summary(result: dict[str, Any], *, path: str) -> dict[str, Any]:
    """A run reduced to the numbers the budget checks, for one client path.

    Raises:
        KeyError: If ``path`` was not measured.
    """
    if path not in result["per_call_rows"]:
        raise KeyError(f"path {path!r} was not measured")
    per_call: dict[str, dict[str, float]] = {}
    for kind, rows in result["per_call_rows"][path].items():
        per_call[kind] = {
            "wall_p50_ms": summarise([r["wall_ms"] for r in rows])["p50"],
            "wall_p90_ms": summarise([r["wall_ms"] for r in rows])["p90"],
            "server_cpu_mean_ms": statistics.fmean(r["server_cpu_ms"] for r in rows),
            "server_children_cpu_mean_ms": statistics.fmean(
                r["server_children_cpu_ms"] for r in rows
            ),
            "peak_rss_delta_kib_max": max(r["peak_rss_delta_kib"] for r in rows),
            "read_bytes_mean": statistics.fmean(r["read_bytes"] for r in rows),
            "write_bytes_mean": statistics.fmean(r["write_bytes"] for r in rows),
        }
    return {
        "path": path,
        "valid": bool(result["valid"]),
        "idle_rss_kib": result["idle"]["status"]["VmRSS"],
        "measured_rss_growth_kib": result["final"]["status"]["VmRSS"]
        - result["after_warmup"]["status"]["VmRSS"],
        "per_call": per_call,
    }


def _positive(document: dict[str, Any], key: str) -> float:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"budget key {key!r} must be a positive number, got {value!r}")
    return float(value)


def _per_payload(document: dict[str, Any], key: str) -> dict[str, float]:
    raw = document.get(key)
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"budget key {key!r} must be a non-empty mapping")
    return {str(name): _positive(raw, name) for name in raw}


def load_budget(path: Path) -> DaemonBudget:
    """Read and validate the daemon budget file.

    Raises:
        ValueError: If a key is missing or not a positive number.
    """
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{path} must hold a JSON object")
    client_path = document.get("path")
    if client_path not in PATHS:
        raise ValueError(f"budget key 'path' must be one of {PATHS}, got {client_path!r}")
    return DaemonBudget(
        path=client_path,
        idle_rss_kib=_positive(document, "idle_rss_kib"),
        per_call_peak_rss_kib=_positive(document, "per_call_peak_rss_kib"),
        measured_rss_growth_kib=_positive(document, "measured_rss_growth_kib"),
        per_call_read_bytes=_positive(document, "per_call_read_bytes"),
        per_call_write_bytes=_positive(document, "per_call_write_bytes"),
        per_call_wall_p50_ms=_per_payload(document, "per_call_wall_p50_ms"),
        per_call_cpu_ms=_per_payload(document, "per_call_cpu_ms"),
    )


def check_budget(summary: dict[str, Any], budget: DaemonBudget) -> list[str]:
    """Every number of ``summary`` over ``budget``, as readable lines; empty passes."""
    violations: list[str] = []
    if not summary["valid"]:
        violations.append("run invalid: a response did not match its expected decision")
    if summary["idle_rss_kib"] > budget.idle_rss_kib:
        violations.append(
            f"idle RSS {summary['idle_rss_kib']:.0f} KiB > {budget.idle_rss_kib:.0f} KiB"
        )
    if summary["measured_rss_growth_kib"] > budget.measured_rss_growth_kib:
        violations.append(
            f"RSS growth over the measured calls {summary['measured_rss_growth_kib']:.0f} KiB"
            f" > {budget.measured_rss_growth_kib:.0f} KiB"
        )
    for kind in sorted(set(budget.per_call_wall_p50_ms) | set(budget.per_call_cpu_ms)):
        stats = summary["per_call"].get(kind)
        if stats is None:
            violations.append(f"{kind}: not measured")
            continue
        violations.extend(_payload_violations(kind, stats, budget))
    return violations


def _payload_violations(kind: str, stats: dict[str, float], budget: DaemonBudget) -> list[str]:
    bounds = (
        ("wall p50", "wall_p50_ms", budget.per_call_wall_p50_ms.get(kind), "ms"),
        ("server CPU", "server_cpu_mean_ms", budget.per_call_cpu_ms.get(kind), "ms"),
        ("peak RSS over pre-call", "peak_rss_delta_kib_max", budget.per_call_peak_rss_kib, "KiB"),
        ("read_bytes", "read_bytes_mean", budget.per_call_read_bytes, "B"),
        ("write_bytes", "write_bytes_mean", budget.per_call_write_bytes, "B"),
    )
    return [
        f"{kind}: {label} {stats[key]:.2f} {unit} > {limit:.2f} {unit}"
        for label, key, limit, unit in bounds
        if limit is not None and stats[key] > limit
    ]


# ---------------------------------------------------------------- payloads and clients
def make_transcript(path: Path, project: Path) -> None:
    """A real-shaped transcript of Read tool uses, for the payloads to point at."""
    lines = []
    for i in range(TRANSCRIPT_ENTRIES):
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


def encode(project: Path, transcript: Path, tool: str, tool_input: dict[str, Any], i: int) -> bytes:
    """A PreToolUse envelope carrying every field Claude Code sends."""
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


def payloads(project: Path, transcript: Path) -> dict[str, bytes]:
    """The five standard payloads, keyed by kind."""
    chain = str(project / "src/claude_code_hooks_daemon/core/chain.py")
    document = json.loads((project / WRITE16K_PAYLOAD).read_text(encoding="utf-8"))
    content = document["hook_input"]["tool_input"]["content"]
    header = "from __future__ import annotations\n"
    tools: dict[str, tuple[str, dict[str, Any]]] = {
        "read": ("Read", {"file_path": str(project / "README.md")}),
        "edit": (
            "Edit",
            {
                "file_path": chain,
                "old_string": header,
                "new_string": header.replace("\n", "  \n"),
                "replace_all": False,
            },
        ),
        "bash": ("Bash", {"command": "git status --short", "description": "Show status"}),
        "write16k": (
            "Write",
            {"file_path": str(project / "untracked/scratch/bench_target.py"), "content": content},
        ),
        "deny_control": ("Bash", {"command": "git reset --hard HEAD~1", "description": "Discard"}),
    }
    return {
        kind: encode(project, transcript, tool, tool_input, i)
        for i, (kind, (tool, tool_input)) in enumerate(tools.items())
    }


Sender = Callable[[bytes], tuple[float, bytes]]


def via_socket(sock_path: str, body: bytes) -> tuple[float, bytes]:
    """Wall ms and reply of one request sent straight to the per-event socket."""
    start = time.perf_counter()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(sock_path)
        client.sendall(body)
        client.shutdown(socket.SHUT_WR)
        chunks = []
        while chunk := client.recv(RECV_BYTES):
            chunks.append(chunk)
    return (time.perf_counter() - start) * MS, b"".join(chunks)


def via_process(argv: list[str], env: dict[str, str], body: bytes) -> tuple[float, bytes]:
    """Wall ms and stdout of one request sent through a client process."""
    start = time.perf_counter()
    done = subprocess.run(  # nosec B603 - argv list, no shell
        argv, input=body, capture_output=True, env=env, check=False, timeout=START_TIMEOUT_S
    )
    return (time.perf_counter() - start) * MS, done.stdout


# ---------------------------------------------------------------- daemon lifecycle
def _cli(
    python: str, project: Path, command: str, timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603 - argv list, no shell
        [python, "-m", CLI_MODULE, "--project-root", str(project), command],
        capture_output=True,
        text=True,
        check=False,
        start_new_session=True,
        timeout=timeout,
    )


def start_daemon(python: str, project: Path) -> tuple[int, float]:
    """Start the daemon under test; returns its PID and the ``start`` wall seconds."""
    t0 = time.perf_counter()
    done = _cli(python, project, "start", START_TIMEOUT_S)
    print("START:", done.stdout.strip(), flush=True)
    return parse_start_pid(done.stdout + done.stderr), time.perf_counter() - t0


def stop_daemon(python: str, project: Path, pid: int) -> dict[str, Any]:
    """Stop it with ``cli stop``; signal its own process group only if that fails."""
    pgid = os.getpgid(pid)
    done = _cli(python, project, "stop", STOP_TIMEOUT_S)
    for _ in range(STOP_POLLS):
        if not Path(f"/proc/{pid}").exists():
            break
        time.sleep(POLL_S)
    alive = Path(f"/proc/{pid}").exists()
    if alive:
        os.killpg(pgid, signal.SIGTERM)
        time.sleep(KILL_GRACE_S)
    return {
        "stop_stdout": done.stdout.strip(),
        "needed_killpg": alive,
        "gone": not Path(f"/proc/{pid}").exists(),
    }


def settle(pid: int) -> dict[str, Any]:
    """Wait for ``SETTLE_QUIET_SAMPLES`` quiet 1 s samples in a row (or give up)."""
    t0 = time.perf_counter()
    stable = 0
    prev_rss, prev_cpu = read_status(pid)["VmRSS"], read_cpu(pid).self_s
    while time.perf_counter() - t0 < SETTLE_MAX_S and stable < SETTLE_QUIET_SAMPLES:
        time.sleep(1.0)
        rss, cpu = read_status(pid)["VmRSS"], read_cpu(pid).self_s
        quiet = is_quiet(prev_rss=prev_rss, rss=rss, cpu_delta_s=cpu - prev_cpu)
        stable = stable + 1 if quiet else 0
        prev_rss, prev_cpu = rss, cpu
    return {"settled_after_s": time.perf_counter() - t0, "stable": stable >= SETTLE_QUIET_SAMPLES}


def find_socket(project: Path) -> str:
    """The daemon's PreToolUse per-event socket."""
    if os.environ.get("HOOKS_DAEMON_EVENTS_DIR"):
        return str(Path(os.environ["HOOKS_DAEMON_EVENTS_DIR"]) / "pre-tool-use.sock")
    suffix = host_suffix(default_hostname())
    events_dir = project / "untracked" / f"events{suffix}"
    location = project / "untracked" / f"events{suffix}.location"
    if not events_dir.is_dir() and location.is_file():
        events_dir = Path(location.read_text(encoding="utf-8").splitlines()[1])
    return str(events_dir / "pre-tool-use.sock")


def wait_for_socket(sock: str) -> float:
    """Seconds until the per-event socket exists.

    Raises:
        RuntimeError: If it never appears.
    """
    t0 = time.perf_counter()
    while not Path(sock).is_socket():
        if time.perf_counter() - t0 > SOCKET_WAIT_S:
            raise RuntimeError(f"per-event socket never appeared: {sock}")
        time.sleep(POLL_S)
    return time.perf_counter() - t0


# ---------------------------------------------------------------- measurement
def one_call(pid: int, send: Sender, body: bytes) -> tuple[dict[str, float], bytes]:
    """One request with the daemon's ``/proc`` read before and after it."""
    rss0 = read_status(pid)["VmRSS"]
    Path(f"/proc/{pid}/clear_refs").write_text(CLEAR_REFS_RESET_HWM, encoding="ascii")
    io0, cpu0 = read_io(pid), read_cpu(pid)
    wall, raw = send(body)
    cpu1, io1, status = read_cpu(pid), read_io(pid), read_status(pid)
    row = {
        "wall_ms": wall,
        "server_cpu_ms": (cpu1.self_s - cpu0.self_s) * MS,
        "server_children_cpu_ms": (cpu1.children_s - cpu0.children_s) * MS,
        "peak_rss_delta_kib": float(status["VmHWM"] - rss0),
        "rss_after_delta_kib": float(status["VmRSS"] - rss0),
    }
    for key in IO_DELTAS:
        row[key] = float(io1[key] - io0[key])
    return row, raw


def measure(
    pid: int,
    senders: dict[str, Sender],
    bodies: dict[str, bytes],
    paths: list[str],
    rounds: int,
    warmup: int,
) -> dict[str, Any]:
    """Warm up, then ``rounds`` checked rounds of every payload through every path."""
    kinds = list(bodies)
    for _ in range(warmup):
        for kind in kinds:
            for path in paths:
                senders[path](bodies[kind])
    res: dict[str, Any] = {"after_warmup": {"status": read_status(pid)}}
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
        for kind in order:
            for j in range(len(paths)):
                path = paths[(rnd + j) % len(paths)]
                row, raw = one_call(pid, senders[path], bodies[kind])
                rows[path][kind].append(row)
                outcome = check_response(kind, raw)
                checks["total"] += 1
                tally = checks["verdicts"].setdefault(f"{path}/{kind}", {})
                tally[outcome.verdict] = tally.get(outcome.verdict, 0) + 1
                checks["samples"].setdefault(kind, raw.decode("utf-8", "replace")[:SAMPLE_CHARS])
                if not outcome.ok:
                    checks["failed"] += 1
                    checks["failures"].append({"path": path, "kind": kind, "why": outcome.why})
        loads.append(os.getloadavg()[0])
    res.update(
        {
            "checks": checks,
            "valid": checks["failed"] == 0,
            "load1_during": {
                "min": min(loads),
                "max": max(loads),
                "median": statistics.median(loads),
            },
            "per_call_rows": rows,
        }
    )
    return res


def run(args: argparse.Namespace) -> int:
    """The ``run`` subcommand."""
    project, out_dir = args.project.resolve(), args.out_dir.resolve()
    src = (args.src or project / "src").resolve()
    paths = args.paths.split(",")
    unknown = sorted(set(paths) - set(PATHS))
    if unknown:
        raise SystemExit(f"unknown paths: {', '.join(unknown)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONPATH"] = str(src)
    if args.runtime_dir is not None:
        # The server derives its events dir from the legacy socket's parent, so pinning the
        # socket to a private short dir keeps every listener out of the shared /tmp fallback.
        args.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ["CLAUDE_HOOKS_SOCKET_PATH"] = str(args.runtime_dir / "daemon.sock")
        os.environ["HOOKS_DAEMON_EVENTS_DIR"] = str(
            args.runtime_dir / f"events{host_suffix(default_hostname())}"
        )
    transcript = out_dir / "transcript.jsonl"
    make_transcript(transcript, project)
    bodies = payloads(project, transcript)
    sock = find_socket(project)
    senders: dict[str, Sender] = {"socket": lambda b: via_socket(sock, b)}
    if set(paths) - {"socket"}:
        relay = str(resolve_relay(args.relay, os.environ, main_checkout(Path.cwd())))
        forwarder = str(project / ".claude" / "hooks" / "pre-tool-use")
        env = dict(os.environ, HOOKS_DAEMON_RELAY_BINARY=relay)
        relay_env = dict(env, HOOKS_DAEMON_RELAY_DAEMON_ROOT=str(project))
        relay_argv = [relay, sock, "--fallback", forwarder, "--timeout-ms", RELAY_TIMEOUT_MS]
        senders["relay"] = lambda b: via_process(relay_argv, relay_env, b)
        senders["forwarder"] = lambda b: via_process(["bash", forwarder], env, b)
    res: dict[str, Any] = {"argv": sys.argv, "loadavg_start": os.getloadavg(), "src": str(src)}
    pid, res["start_cmd_wall_s"] = start_daemon(args.python, project)
    res["daemon_pid"] = pid
    try:
        res["socket_wait_s"] = wait_for_socket(sock)
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        inherited = [e.decode() for e in environ if e.startswith(b"PYTHONPATH=")]
        if inherited != [f"PYTHONPATH={src}"]:
            raise RuntimeError(f"daemon did not inherit PYTHONPATH: {inherited}")
        res["settle"] = settle(pid)
        res["startup_cpu_s"] = read_cpu(pid).self_s
        res["idle"] = {
            "status": read_status(pid),
            "smaps_rollup": read_smaps_rollup(pid),
            "io": read_io(pid),
            "loadavg": os.getloadavg(),
        }
        res.update(measure(pid, senders, bodies, paths, args.rounds, args.warmup))
        res["final"] = {
            "status": read_status(pid),
            "smaps_rollup": read_smaps_rollup(pid),
            "io": read_io(pid),
        }
        res["summary"] = {p: build_summary(res, path=p) for p in paths}
        for path in paths:
            for kind, s in res["summary"][path]["per_call"].items():
                print(
                    f"{path:9s} {kind:12s} wall p50 {s['wall_p50_ms']:7.2f} "
                    f"cpu {s['server_cpu_mean_ms']:7.2f} children {s['server_children_cpu_mean_ms']:6.2f} "
                    f"peak+ {s['peak_rss_delta_kib_max']:5.0f} KiB wb {s['write_bytes_mean']:.0f}"
                )
        print(
            "valid:",
            res["valid"],
            "checks",
            res["checks"]["total"],
            "failed",
            res["checks"]["failed"],
        )
    finally:
        res["stop"] = stop_daemon(args.python, project, pid)
        res["loadavg_end"] = os.getloadavg()
        (out_dir / "percall.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print("STOP:", res["stop"], flush=True)
    return 0 if res.get("valid") else 1


def check(result_file: Path, budget_file: Path) -> int:
    """The ``check`` subcommand."""
    budget = load_budget(budget_file)
    result = json.loads(result_file.read_text(encoding="utf-8"))
    violations = check_budget(build_summary(result, path=budget.path), budget)
    print("\n".join(violations) if violations else "PASS: inside the daemon budget")
    return 1 if violations else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Checked per-call run against an isolated daemon.")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="start a separate daemon, measure it, stop it")
    run_p.add_argument("project", type=Path)
    run_p.add_argument("out_dir", type=Path)
    run_p.add_argument("--src", type=Path, default=None, help="default: PROJECT/src")
    run_p.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS)
    run_p.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    run_p.add_argument("--paths", default="socket", help=f"comma-separated, of {', '.join(PATHS)}")
    run_p.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="private short dir for the daemon's sockets (long project paths)",
    )
    run_p.add_argument("--relay", type=Path, default=None)
    run_p.add_argument("--python", default=sys.executable)
    check_p = sub.add_parser("check", help="compare a percall.json with the daemon budget")
    check_p.add_argument("result", type=Path)
    check_p.add_argument("--budget-file", type=Path, default=DEFAULT_BUDGET_FILE)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parser().parse_args(argv)
    if args.command == "check":
        return check(args.result, args.budget_file)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
