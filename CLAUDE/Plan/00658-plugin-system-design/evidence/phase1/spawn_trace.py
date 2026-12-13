#!/usr/bin/env python3
"""Plan 00658 Task 1.4: which handlers spawn subprocesses, what they run, and the children's cost.

Two modes over a throwaway checkout PROJECT (a `git archive` of the tree under test, committed):

  trace   In-process. Builds the controller the way daemon start-up does (as
          scripts/perf/hot_path_bench.py does), wraps every handler's matches()/handle() of
          every event so the running handler is known, and patches subprocess.Popen.__init__
          and os.waitpid (reaping through os.wait4) so each spawn is attributed to its
          handler with its argv, its own CPU (rusage of the reaped child) and its wall time.
          Each payload is sent SENDS times: send 1 is cold, later sends show any cache.
  daemon  A separate daemon for PROJECT (its own socket and runtime dir), each payload sent
          SENDS times to its event's socket; per call, the daemon's own CPU and its reaped
          children's CPU (cutime+cstime deltas from /proc/<pid>/stat) and the wall time.

Usage:
  spawn_trace.py trace  PROJECT OUT.json [--sends N] [--only a,b]
  spawn_trace.py daemon PROJECT OUT.json --runtime-dir DIR [--sends N] [--only a,b]

Run with the tree's src on PYTHONPATH. Nothing here touches any other daemon.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

PERF_DIR = Path(__file__).resolve().parents[5] / "scripts" / "perf"
SESSION = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
EVENT_SOCKETS = {
    "PreToolUse": "pre-tool-use.sock",
    "PostToolUse": "post-tool-use.sock",
    "UserPromptSubmit": "user-prompt-submit.sock",
    "Stop": "stop.sock",
    "SubagentStop": "subagent-stop.sock",
    "SessionStart": "session-start.sock",
}


def _tool(name: str) -> ModuleType:
    """A scripts/perf tool loaded by path (its own sibling imports resolve from PERF_DIR)."""
    if str(PERF_DIR) not in sys.path:
        sys.path.insert(0, str(PERF_DIR))
    spec = importlib.util.spec_from_file_location(name, PERF_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


pcb = _tool("percall_bench")
common = _tool("perf_common")


def corpus(project: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """(name, event, extra hook-input fields) for every payload."""
    py = str(project / "src/claude_code_hooks_daemon/core/chain.py")
    ts = str(project / "web/sample.ts")
    py_text = Path(py).read_text(encoding="utf-8")
    ts_text = Path(ts).read_text(encoding="utf-8")

    def bash(cmd: str) -> dict[str, Any]:
        return {"tool_name": "Bash", "tool_input": {"command": cmd, "description": "bench"}}

    def post(base: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
        return {**base, "tool_response": response}

    ok = {"stdout": "", "stderr": "", "interrupted": False, "isImage": False}
    write_py = {"tool_name": "Write", "tool_input": {"file_path": py, "content": py_text}}
    edit_py = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": py,
            "old_string": "from __future__",
            "new_string": "from __future__",
            "replace_all": False,
        },
    }
    write_ts = {"tool_name": "Write", "tool_input": {"file_path": ts, "content": ts_text}}
    pre = [
        ("pre_bash_ls", bash("ls -la")),
        ("pre_bash_git_status", bash("git status --short")),
        ("pre_bash_git_log", bash("git log --oneline -5")),
        ("pre_bash_git_commit", bash("git commit -m 'bench commit'")),
        ("pre_bash_git_merge", bash("git merge feature-branch")),
        ("pre_bash_git_push", bash("git push origin main")),
        ("pre_bash_checkout_b", bash("git checkout -b bench-branch")),
        ("pre_bash_gh_issue_view", bash("gh issue view 12 --comments")),
        ("pre_bash_gh_issue_create", bash("gh issue create --title bench --body-file notes.txt")),
        ("pre_bash_pytest", bash("pytest tests/unit/core/test_chain.py")),
        ("pre_read", {"tool_name": "Read", "tool_input": {"file_path": py}}),
        ("pre_edit_py", edit_py),
        ("pre_write_py", write_py),
        ("pre_write_ts", write_ts),
    ]
    postt = [
        ("post_bash_git_status", post(bash("git status --short"), ok)),
        ("post_bash_git_commit", post(bash("git commit -m 'bench commit'"), ok)),
        ("post_bash_git_merge", post(bash("git merge feature-branch"), ok)),
        ("post_write_py", post(write_py, {"filePath": py, "success": True})),
        ("post_edit_py", post(edit_py, {"filePath": py, "success": True})),
        ("post_write_ts", post(write_ts, {"filePath": ts, "success": True})),
    ]
    out: list[tuple[str, str, dict[str, Any]]] = [(n, "PreToolUse", f) for n, f in pre]
    out += [(n, "PostToolUse", f) for n, f in postt]
    out += [
        ("user_prompt", "UserPromptSubmit", {"prompt": "please run the tests"}),
        ("stop", "Stop", {"stop_hook_active": False}),
        ("subagent_stop", "SubagentStop", {"stop_hook_active": False, "agent_id": "a1"}),
        ("session_start_startup", "SessionStart", {"source": "startup"}),
        ("session_start_compact", "SessionStart", {"source": "compact"}),
    ]
    return out


def hook_input(
    project: Path, transcript: Path, event: str, fields: dict[str, Any], i: int
) -> dict[str, Any]:
    return {
        "session_id": SESSION,
        "transcript_path": str(transcript),
        "cwd": str(project),
        "permission_mode": "bypassPermissions",
        "hook_event_name": event,
        "tool_use_id": f"toolu_spawn_{i:04d}",
        **fields,
    }


# ------------------------------------------------------------------ in-process trace
STATE = threading.local()
PENDING: dict[int, dict[str, Any]] = {}
SPAWNS: list[dict[str, Any]] = []
_LOCK = threading.Lock()


def install_spawn_hooks() -> None:
    orig_init = subprocess.Popen.__init__
    orig_waitpid = os.waitpid

    def traced_init(self: Any, args: Any, *a: Any, **kw: Any) -> None:
        t0 = time.perf_counter()
        orig_init(self, args, *a, **kw)
        argv = [str(x) for x in args] if isinstance(args, (list, tuple)) else [str(args)]
        where = (
            getattr(STATE, "handler", None)
            or f"<outside a handler: {threading.current_thread().name}>"
        )
        rec = {"handler": where, "argv": argv[:8], "pid": self.pid, "t0": t0}
        with _LOCK:
            PENDING[self.pid] = rec
            SPAWNS.append(rec)

    def traced_waitpid(pid: int, options: int) -> tuple[int, int]:
        with _LOCK:
            tracked = pid in PENDING
        if not tracked:
            return orig_waitpid(pid, options)
        got, status, ru = os.wait4(pid, options)
        if got == pid:
            with _LOCK:
                rec = PENDING.pop(pid)
            rec["child_cpu_ms"] = (ru.ru_utime + ru.ru_stime) * 1000
            rec["wall_ms"] = (time.perf_counter() - rec["t0"]) * 1000
        return got, status

    subprocess.Popen.__init__ = traced_init
    os.waitpid = traced_waitpid


def wrap_handlers(controller: Any) -> int:
    classes: set[type] = set()
    for handlers in controller.get_router().get_all_handlers().values():
        classes.update(type(h) for h in handlers)
    for cls in classes:
        for name in ("matches", "handle"):
            original = getattr(cls, name)

            def wrapped(handler: Any, *a: Any, _orig: Any = original, **kw: Any) -> Any:
                previous = getattr(STATE, "handler", None)
                STATE.handler = handler.name
                try:
                    return _orig(handler, *a, **kw)
                finally:
                    STATE.handler = previous

            setattr(cls, name, wrapped)
    return len(classes)


def trace(project: Path, out: Path, sends: int, only: set[str] | None) -> dict[str, Any]:
    sys.path.insert(0, str(project / "src"))
    hot_path_bench = _tool("hot_path_bench")
    controller = hot_path_bench.build_controller(project)
    n_classes = wrap_handlers(controller)
    install_spawn_hooks()
    transcript = out.parent / "spawn-transcript.jsonl"
    pcb.make_transcript(transcript, project)
    results: list[dict[str, Any]] = []
    for i, (name, event, fields) in enumerate(corpus(project)):
        if only and name not in only:
            continue
        for send in range(1, sends + 1):
            request = {
                "event": event,
                "hook_input": hook_input(project, transcript, event, fields, i),
            }
            with _LOCK:
                SPAWNS.clear()
            c0, w0 = time.process_time(), time.perf_counter()
            reply = controller.process_request(json.loads(json.dumps(request)))
            wall, cpu = (time.perf_counter() - w0) * 1000, (time.process_time() - c0) * 1000
            time.sleep(0.05)
            with _LOCK:
                spawns = [{k: v for k, v in s.items() if k not in ("t0", "pid")} for s in SPAWNS]
            results.append(
                {
                    "payload": name,
                    "event": event,
                    "send": send,
                    "request_wall_ms": wall,
                    "request_cpu_ms_this_process": cpu,
                    "spawns": spawns,
                    "reply_head": json.dumps(reply)[:200],
                }
            )
            shown = "; ".join(
                f"{s['handler']}:{Path(s['argv'][0]).name} {' '.join(s['argv'][1:5])} "
                f"{s.get('child_cpu_ms', float('nan')):.1f}ms"
                for s in spawns
            )
            print(
                f"{name:26s} send {send}: {len(spawns)} spawns, wall {wall:7.1f} ms {shown}"[:900],
                flush=True,
            )
    hot_path_bench.release_project()
    return {
        "mode": "trace",
        "project": str(project),
        "handler_classes": n_classes,
        "results": results,
    }


# ------------------------------------------------------------------ separate daemon
def daemon(
    project: Path, out: Path, sends: int, only: set[str] | None, runtime_dir: Path
) -> dict[str, Any]:
    os.environ["PYTHONPATH"] = str(project / "src")
    runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["CLAUDE_HOOKS_SOCKET_PATH"] = str(runtime_dir / "daemon.sock")
    events_dir = runtime_dir / f"events{common.host_suffix(common.default_hostname())}"
    os.environ["HOOKS_DAEMON_EVENTS_DIR"] = str(events_dir)
    transcript = out.parent / "spawn-transcript.jsonl"
    pcb.make_transcript(transcript, project)
    hostname = common.default_hostname()
    pcb.refuse_existing_daemon(project, pcb.daemon_sockets(project, os.environ, hostname))
    started, start_wall = pcb.start_daemon(sys.executable, project)
    pid = started.pid
    res: dict[str, Any] = {
        "mode": "daemon",
        "project": str(project),
        "pid": pid,
        "start_wall_s": start_wall,
    }
    try:
        pcb.wait_for_socket(str(events_dir / "pre-tool-use.sock"))
        res["settle"] = pcb.settle(pid)
        res["sockets"] = sorted(p.name for p in events_dir.iterdir())
        rows = []
        for i, (name, event, fields) in enumerate(corpus(project)):
            if only and name not in only:
                continue
            sock = events_dir / EVENT_SOCKETS[event]
            if not sock.is_socket():
                rows.append({"payload": name, "skipped": f"no socket {sock.name}"})
                continue
            body = json.dumps(hook_input(project, transcript, event, fields, i)).encode()
            for send in range(1, sends + 1):
                c0 = common.read_cpu(pid)
                wall, raw = pcb.via_socket(str(sock), body)
                time.sleep(0.3)
                c1 = common.read_cpu(pid)
                row = {
                    "payload": name,
                    "event": event,
                    "send": send,
                    "wall_ms": wall,
                    "server_cpu_ms": (c1.self_s - c0.self_s) * 1000,
                    "children_cpu_ms": (c1.children_s - c0.children_s) * 1000,
                    "verdict": common.classify_response(raw),
                }
                rows.append(row)
                print(json.dumps(row), flush=True)
        res["rows"] = rows
    finally:
        res["stop"] = pcb.stop_daemon(sys.executable, project, started)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("trace", "daemon"))
    ap.add_argument("project", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--sends", type=int, default=3)
    ap.add_argument("--only", default="")
    ap.add_argument("--runtime-dir", type=Path, default=None)
    args = ap.parse_args()
    project, out = args.project.resolve(), args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    only = set(args.only.split(",")) if args.only else None
    res: dict[str, Any] = {
        "argv": sys.argv,
        "loadavg_start": os.getloadavg(),
        "host": socket.gethostname(),
    }
    if args.mode == "trace":
        res.update(trace(project, out, args.sends, only))
    else:
        if args.runtime_dir is None:
            raise SystemExit("daemon mode needs --runtime-dir")
        res.update(daemon(project, out, args.sends, only, args.runtime_dir))
    res["loadavg_end"] = os.getloadavg()
    out.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
