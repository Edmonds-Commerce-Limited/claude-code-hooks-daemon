#!/usr/bin/env python3
"""EVIDENCE ONLY (Plan 00658 Task 1.3): where an isolated daemon's memory goes as it warms up.

Not product code and not a bench to keep running: it exists to produce the numbers in
``subagent-reports/261213-task-1.3-tracemalloc.md`` and is kept so they can be rerun.
Run it as ``python -P`` with ``PYTHONPATH=<checkout>/scripts/perf``: it imports
``percall_bench`` and ``perf_common`` from there, and ``-P`` keeps this directory's older
``percall_bench.py`` copy from shadowing them.

Subcommands:
    drive    start an ISOLATED daemon for PROJECT (a throwaway ``git archive`` checkout) with
             ``PYTHONTRACEMALLOC`` frames and the daemon's own opt-in profiler
             (``HOOKS_DAEMON_TRACEMALLOC`` with an interval), drive it with a mixed load, copy
             the profiler's snapshot that follows each phase boundary, record ``/proc`` RSS
             beside it, then stop it. ``--no-trace`` runs the same load with tracing off, for
             the RSS a traced run inflates.
    analyse  compare the labelled snapshots: top growth sites by line, tracebacks of the
             biggest, per-file totals, and the traced total against the recorded RSS.

Safety: start, stop and the PID/start-tick checks are ``scripts/perf/percall_bench.py``'s own
(``start_daemon``, ``stop_daemon``, ``is_same_process``, ``refuse_existing_daemon``). The
daemon's sockets live in ``--runtime-dir``; no other daemon's socket is ever opened.
"""

from __future__ import annotations

import argparse
import json
import linecache
import os
import shutil
import signal
import socket
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import percall_bench as pb
from perf_common import (
    classify_response,
    default_hostname,
    host_suffix,
    read_smaps_rollup,
    read_status,
)

SESSIONS = 6
TRANSCRIPT_GROWTH_PER_CALL = 2
SNAP_WAIT_S = 240.0
RECV = 65536
EVENT_NAMES = {
    "user-prompt-submit": "UserPromptSubmit",
    "post-tool-use": "PostToolUse",
    "stop": "Stop",
    "session-start": "SessionStart",
    "subagent-stop": "SubagentStop",
    "status-line": "StatusLine",
}
# 32 calls a turn: one prompt, one Stop, a status-line refresh every fourth call.
CYCLE = (
    "user-prompt-submit",
    "read",
    "status-line",
    "edit",
    "post-tool-use",
    "bash",
    "post-tool-use",
    "status-line",
    "read",
    "write16k",
    "post-tool-use",
    "status-line",
    "bash",
    "post-tool-use",
    "deny_control",
    "status-line",
    "read",
    "edit",
    "post-tool-use",
    "status-line",
    "bash",
    "post-tool-use",
    "subagent-stop",
    "status-line",
    "read",
    "edit",
    "post-tool-use",
    "status-line",
    "bash",
    "post-tool-use",
    "stop",
    "status-line",
)


def _session(i: int) -> str:
    return f"bbbbbbbb-bbbb-bbbb-bbbb-{i:012d}"


def _append_transcript(path: Path, session: str, n: int, start: int) -> None:
    lines = []
    for k in range(start, start + n):
        content = [
            {
                "type": "tool_use",
                "id": f"toolu_g{k:08d}",
                "name": "Bash",
                "input": {"command": f"ls dir{k}"},
            }
        ]
        message = {
            "role": "assistant",
            "content": content,
            "usage": {"input_tokens": 10, "output_tokens": 20},
        }
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "sessionId": session,
                    "uuid": f"g-{k}",
                    "requestId": f"req_{k:08d}",
                    "message": message,
                }
            )
        )
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _send(sock: str, body: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(60)
        client.connect(sock)
        client.sendall(body)
        client.shutdown(socket.SHUT_WR)
        chunks = []
        while chunk := client.recv(RECV):
            chunks.append(chunk)
    return b"".join(chunks)


class Load:
    """A mixed, ever-changing load across several sessions and growing transcripts."""

    def __init__(self, project: Path, out: Path, events_dir: Path) -> None:
        self.project = project
        self.events_dir = events_dir
        self.transcripts = [out / f"transcript-{i}.jsonl" for i in range(SESSIONS)]
        for t in self.transcripts:
            pb.make_transcript(t, project)
        self.lens = [pb.TRANSCRIPT_ENTRIES] * SESSIONS
        doc = json.loads((project / pb.WRITE16K_PAYLOAD).read_text(encoding="utf-8"))
        self.write_content = doc["hook_input"]["tool_input"]["content"]
        self.n = 0
        self.verdicts: dict[str, dict[str, int]] = {}
        self.wall_s: dict[str, float] = {}
        self.deny_ok = 0
        self.deny_total = 0

    def _base(self, s: int, event: str) -> dict[str, Any]:
        return {
            "session_id": _session(s),
            "transcript_path": str(self.transcripts[s]),
            "cwd": str(self.project),
            "permission_mode": "bypassPermissions",
            "hook_event_name": event,
        }

    def _pre(self, s: int, kind: str) -> dict[str, Any]:
        i, p = self.n, self.project
        core = p / "src/claude_code_hooks_daemon/core"
        tools: dict[str, tuple[str, dict[str, Any]]] = {
            "read": ("Read", {"file_path": str(core / ("chain.py" if i % 2 else "router.py"))}),
            "edit": (
                "Edit",
                {
                    "file_path": str(p / f"untracked/scratch/e{i % 400}.py"),
                    "old_string": "a = 1\n",
                    "new_string": f"a = {i}\n",
                    "replace_all": False,
                },
            ),
            "bash": (
                "Bash",
                {
                    "command": f"git log --oneline -n {i % 50 + 1} -- src/x{i}.py",
                    "description": "Show log",
                },
            ),
            "write16k": (
                "Write",
                {"file_path": str(p / f"untracked/scratch/w{i}.py"), "content": self.write_content},
            ),
            "deny_control": (
                "Bash",
                {"command": "git reset --hard HEAD~1", "description": "Discard"},
            ),
        }
        tool, tool_input = tools[kind]
        return self._base(s, "PreToolUse") | {
            "tool_name": tool,
            "tool_input": tool_input,
            "tool_use_id": f"toolu_d{i:08d}",
        }

    def _other(self, s: int, kind: str) -> dict[str, Any]:
        i = self.n
        body = self._base(s, EVENT_NAMES[kind])
        if kind == "user-prompt-submit":
            body["prompt"] = f"Please look at item {i} and fix the failing test in module {i % 37}."
        elif kind == "post-tool-use":
            body |= {
                "tool_name": "Bash",
                "tool_input": {"command": f"ls dir{i}"},
                "tool_response": {"stdout": "x\n" * 40, "stderr": "", "interrupted": False},
                "tool_use_id": f"toolu_p{i:08d}",
            }
        elif kind == "stop":
            body |= {
                "stop_hook_active": False,
                "last_assistant_message": f"STOPPING BECAUSE: bench step {i} complete.",
            }
        elif kind == "session-start":
            body["source"] = "resume"
        elif kind == "status-line":
            pct = (i % 90) + 5.0
            body |= {
                "model": {"display_name": "Claude Opus", "id": "claude-opus-5-5"},
                "context_window": {
                    "used_percentage": pct,
                    "context_window_size": 200_000,
                    "total_input_tokens": int(pct * 2000),
                },
                "workspace": {"current_dir": str(self.project), "project_dir": str(self.project)},
                "cost": {"total_cost_usd": i / 100, "total_duration_ms": i * 1000},
            }
        else:
            body |= {
                "stop_hook_active": False,
                "agent_id": f"agent{i}",
                "agent_transcript_path": str(self.transcripts[s]),
            }
        return body

    def call(self) -> None:
        i = self.n
        s = i % SESSIONS
        # Each session opens with one SessionStart, as in real use; then the cycle.
        kind = "session-start" if i < SESSIONS else CYCLE[i % len(CYCLE)]
        if kind in pb.EXPECTED:
            sock_name, body = "pre-tool-use", self._pre(s, kind)
        else:
            sock_name, body = kind, self._other(s, kind)
        sock = self.events_dir / f"{sock_name}.sock"
        if sock.is_socket():
            t0 = time.perf_counter()
            raw = _send(str(sock), json.dumps(body).encode())
            self.wall_s[kind] = self.wall_s.get(kind, 0.0) + time.perf_counter() - t0
            verdict = classify_response(raw)
            tally = self.verdicts.setdefault(kind, {})
            tally[verdict] = tally.get(verdict, 0) + 1
            if kind == "deny_control":
                self.deny_total += 1
                self.deny_ok += int(verdict == "deny" and pb.CONTROL_RULE in raw)
        _append_transcript(
            self.transcripts[s], _session(s), TRANSCRIPT_GROWTH_PER_CALL, self.lens[s]
        )
        self.lens[s] += TRANSCRIPT_GROWTH_PER_CALL
        self.n += 1


def _proc(pid: int) -> dict[str, Any]:
    return {"status": read_status(pid), "smaps_rollup": read_smaps_rollup(pid)}


def _await_snapshot(snap_dir: Path, after: float, daemon: pb.StartedDaemon) -> Path | None:
    deadline = time.time() + SNAP_WAIT_S
    while time.time() < deadline:
        if not pb.is_same_process(daemon):
            raise RuntimeError("daemon under test is gone")
        fresh = []
        if snap_dir.is_dir():
            fresh = [p for p in snap_dir.glob("*.snap") if p.stat().st_mtime > after]
        if fresh:
            newest = max(fresh, key=lambda p: p.stat().st_mtime)
            size = -1
            while newest.stat().st_size != size:
                size = newest.stat().st_size
                time.sleep(1.0)
            return newest
        time.sleep(0.5)
    return None


def _configure_env(args: argparse.Namespace, project: Path, events_dir: Path) -> None:
    os.environ["PYTHONPATH"] = str(project / "src")
    os.environ["CLAUDE_HOOKS_SOCKET_PATH"] = str(args.runtime_dir / "daemon.sock")
    os.environ["HOOKS_DAEMON_EVENTS_DIR"] = str(events_dir)
    for key in (
        "PYTHONTRACEMALLOC",
        "HOOKS_DAEMON_TRACEMALLOC",
        "HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS",
    ):
        os.environ.pop(key, None)
    if not args.no_trace:
        # PYTHONTRACEMALLOC is inherited by every Python helper the daemon spawns, which
        # slows SessionStart and Stop by an order of magnitude; --frames 0 leaves it unset
        # and relies on the daemon's own profiler (one frame, started after the imports).
        if args.frames > 0:
            os.environ["PYTHONTRACEMALLOC"] = str(args.frames)
        os.environ["HOOKS_DAEMON_TRACEMALLOC"] = "1"
        os.environ["HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS"] = str(args.interval)


def _phase(
    args: argparse.Namespace,
    load: Load,
    daemon: pb.StartedDaemon,
    label: str,
    calls: int,
    snap_dir: Path,
    out: Path,
) -> dict[str, Any]:
    t0 = time.time()
    done = 0
    while done < calls and time.time() < args.hard_stop:
        load.call()
        done += 1
    mark = time.time()
    entry: dict[str, Any] = {
        "label": label,
        "calls": done,
        "total_calls": load.n,
        "drive_s": mark - t0,
        "proc_at_boundary": _proc(daemon.pid),
    }
    if args.no_trace:
        time.sleep(args.interval / 2)
        entry["proc_after_pause"] = _proc(daemon.pid)
    else:
        snap = _await_snapshot(snap_dir, mark, daemon)
        if snap is not None:
            kept = out / f"{label}.snap"
            shutil.copy2(snap, kept)
            entry["snapshot"] = str(kept)
        entry["proc_after_snapshot"] = _proc(daemon.pid)
    return entry


def _terminate(signum: int, _frame: object) -> None:
    """An outer ``timeout`` still reaches the ``finally`` that stops the daemon."""
    raise SystemExit(f"signal {signum}: stopping the daemon under test")


def drive(args: argparse.Namespace) -> int:
    project, out = args.project.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    args.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    events_dir = args.runtime_dir / f"events{host_suffix(default_hostname())}"
    _configure_env(args, project, events_dir)
    pb.refuse_existing_daemon(project, pb.daemon_sockets(project, os.environ, default_hostname()))
    snap_dir = project / "untracked" / "tracemalloc"
    if snap_dir.is_dir():
        shutil.rmtree(snap_dir)
    load = Load(project, out, events_dir)
    res: dict[str, Any] = {"argv": sys.argv, "trace": not args.no_trace, "phases": []}
    signal.signal(signal.SIGTERM, _terminate)
    daemon, res["start_wall_s"] = pb.start_daemon(args.python, project)
    res["pid"] = daemon.pid
    try:
        pb.wait_for_socket(str(events_dir / "pre-tool-use.sock"))
        res["sockets"] = sorted(p.name for p in events_dir.glob("*.sock"))
        # A fixed idle wait, not pb.settle: the profiler's interval dumps keep the CPU from
        # ever reading quiet, so settle would always run to its 240 s limit.
        time.sleep(args.idle_wait)
        res["idle_wait_s"] = args.idle_wait
        plan = [("start", 0)]
        plan += [(x.split(":")[0], int(x.split(":")[1])) for x in args.phases.split(",")]
        for label, calls in plan:
            entry = _phase(args, load, daemon, label, calls, snap_dir, out)
            rss = entry["proc_at_boundary"]["status"]["VmRSS"]
            print(
                json.dumps(
                    {
                        "label": label,
                        "total_calls": load.n,
                        "rss": rss,
                        "drive_s": round(entry["drive_s"], 1),
                    }
                ),
                flush=True,
            )
            res["phases"].append(entry)
            res["verdicts"], res["wall_s_by_kind"] = load.verdicts, load.wall_s
            (out / "drive.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        res["deny_control"] = {"ok": load.deny_ok, "total": load.deny_total}
    finally:
        res["stop"] = pb.stop_daemon(args.python, project, daemon)
        (out / "drive.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print("STOP:", res["stop"], flush=True)
    return 0 if res["stop"]["gone"] else 1


def _load(path: Path) -> tracemalloc.Snapshot:
    snap = tracemalloc.Snapshot.load(str(path))
    return snap.filter_traces([tracemalloc.Filter(False, tracemalloc.__file__)])


def _short(name: str) -> str:
    for marker in ("/src/", "/lib/python3"):
        if marker in name:
            return name.split(marker, 1)[1]
    return name


def _site(frame: tracemalloc.Frame) -> dict[str, Any]:
    return {
        "file": _short(frame.filename),
        "line": frame.lineno,
        "code": linecache.getline(frame.filename, frame.lineno).strip()[:120],
    }


def _compare(
    later: tracemalloc.Snapshot, first: tracemalloc.Snapshot, args: argparse.Namespace
) -> dict[str, Any]:
    lineno = later.compare_to(first, "lineno")
    files = later.compare_to(first, "filename")
    tb = later.compare_to(first, "traceback")
    return {
        "lineno": [
            _site(d.traceback[0])
            | {
                "size_diff": d.size_diff,
                "count_diff": d.count_diff,
                "size": d.size,
                "count": d.count,
            }
            for d in lineno[: args.top]
        ],
        "filename": [
            {
                "file": _short(d.traceback[0].filename),
                "size_diff": d.size_diff,
                "count_diff": d.count_diff,
                "size": d.size,
            }
            for d in files[: args.top]
        ],
        "traceback": [
            {
                "size_diff": d.size_diff,
                "count_diff": d.count_diff,
                "frames": [_site(f) for f in d.traceback],
            }
            for d in tb[: args.tb_top]
        ],
    }


def analyse(args: argparse.Namespace) -> int:
    out = args.out.resolve()
    phases = json.loads((out / "drive.json").read_text(encoding="utf-8"))["phases"]
    snaps = {e["label"]: _load(Path(e["snapshot"])) for e in phases if "snapshot" in e}
    labels = list(snaps)
    totals = []
    for e in phases:
        if e["label"] in snaps:
            stats = snaps[e["label"]].statistics("filename")
            status = e["proc_after_snapshot"]["status"]
            totals.append(
                {
                    "label": e["label"],
                    "calls": e["total_calls"],
                    "traced_bytes": sum(s.size for s in stats),
                    "traced_blocks": sum(s.count for s in stats),
                    "rss_kib": status["VmRSS"],
                    "anon_kib": status["RssAnon"],
                }
            )
    first, last = snaps[labels[0]], snaps[labels[-1]]
    comparisons = {f"{lab}-vs-{labels[0]}": _compare(snaps[lab], first, args) for lab in labels[1:]}
    if len(labels) >= 3:
        comparisons[f"{labels[-1]}-vs-{labels[-2]}"] = _compare(last, snaps[labels[-2]], args)
    report = {
        "totals": totals,
        "comparisons": comparisons,
        "top_at_start": [
            _site(s.traceback[0]) | {"size": s.size, "count": s.count}
            for s in first.statistics("lineno")[: args.top]
        ],
        "top_files_at_end": [
            {"file": _short(s.traceback[0].filename), "size": s.size, "count": s.count}
            for s in last.statistics("filename")[: args.top]
        ],
    }
    (out / "analysis.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(totals, indent=1))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan 00658 Task 1.3 tracemalloc evidence")
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("drive")
    d.add_argument("project", type=Path)
    d.add_argument("out", type=Path)
    d.add_argument("--runtime-dir", type=Path, required=True)
    d.add_argument("--python", default=sys.executable)
    d.add_argument("--phases", default="warm:300,mid:1500,end:1500", help="label:calls,...")
    d.add_argument("--frames", type=int, default=10)
    d.add_argument("--interval", type=float, default=20.0)
    d.add_argument("--no-trace", action="store_true")
    d.add_argument("--idle-wait", type=float, default=45.0, help="s idle after the socket")
    d.add_argument("--hard-stop", type=float, required=True, help="epoch s; abort the load after")
    a = sub.add_parser("analyse")
    a.add_argument("out", type=Path)
    a.add_argument("--top", type=int, default=25)
    a.add_argument("--tb-top", type=int, default=8)
    args = parser.parse_args()
    return drive(args) if args.cmd == "drive" else analyse(args)


if __name__ == "__main__":
    raise SystemExit(main())
