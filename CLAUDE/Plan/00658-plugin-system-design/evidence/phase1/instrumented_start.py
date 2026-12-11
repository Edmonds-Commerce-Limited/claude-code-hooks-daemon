#!/usr/bin/env python3
"""Start the hooks daemon with in-process instrumentation (Plan 00658 Phase 1, run B).

Installs, before ``cli start`` forks, things that survive a plain ``os.fork``:

- an audit hook counting every audit event, every file opened for writing (path counts),
  every file opened read-only, renames, removals, mkdirs and subprocess spawns;
- counters around ``os.fsync`` and ``os.fdatasync``;
- in the forked daemon (``os.register_at_fork``), a control thread that polls CTL_DIR:
  ``start`` file present -> sampling profiler on (sys._current_frames every SAMPLE_MS);
  ``dump`` file present -> write ``CTL_DIR/dump-<n>.json`` with all counters, then reset.

Usage: instrumented_start.py <ctl_dir> <cli args...>   (e.g. --project-root ROOT start)
"""

from __future__ import annotations

import collections
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

CTL = Path(sys.argv[1])
SAMPLE_S = 0.002
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
IDLE_LEAVES = {
    ("selectors.py", "select"),
    ("threading.py", "wait"),
    ("threading.py", "_wait_for_tstate_lock"),
    ("queue.py", "get"),
    ("socket.py", "accept"),
    ("base_events.py", "_run_once"),
    ("instrumented_start.py", "_control_loop"),
}

STATE: dict[str, Any] = {}


def _reset() -> None:
    STATE["events"] = collections.Counter()
    STATE["write_paths"] = collections.Counter()
    STATE["read_paths"] = collections.Counter()
    STATE["renames"] = collections.Counter()
    STATE["removes"] = collections.Counter()
    STATE["mkdirs"] = collections.Counter()
    STATE["spawns"] = collections.Counter()
    STATE["fsync"] = 0
    STATE["fdatasync"] = 0
    STATE["leaf"] = collections.Counter()
    STATE["inclusive"] = collections.Counter()
    STATE["stacks"] = collections.Counter()
    STATE["busy_samples"] = 0
    STATE["idle_samples"] = 0


_reset()


def _audit(event: str, args: tuple[Any, ...]) -> None:
    STATE["events"][event] += 1
    if event == "open":
        path, mode, flags = args
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & WRITE_FLAGS
        )
        key = "write_paths" if writing else "read_paths"
        STATE[key][str(path)] += 1
    elif event == "os.rename":
        STATE["renames"][f"{args[0]} -> {args[1]}"] += 1
    elif event in ("os.remove", "os.rmdir"):
        STATE["removes"][str(args[0])] += 1
    elif event == "os.mkdir":
        STATE["mkdirs"][str(args[0])] += 1
    elif event in ("subprocess.Popen", "os.posix_spawn", "os.exec"):
        argv = args[1] if len(args) > 1 else args
        STATE["spawns"][str(argv)[:160]] += 1


_real_fsync = os.fsync
_real_fdatasync = os.fdatasync


def _fsync(fd: Any) -> None:
    STATE["fsync"] += 1
    _real_fsync(fd)


def _fdatasync(fd: Any) -> None:
    STATE["fdatasync"] += 1
    _real_fdatasync(fd)


def _frame_key(frame: Any) -> str:
    code = frame.f_code
    return f"{os.path.basename(code.co_filename)}:{code.co_name}"


def _sample(own: int) -> None:
    for tid, frame in sys._current_frames().items():
        if tid == own:
            continue
        leaf = frame.f_code
        if (os.path.basename(leaf.co_filename), leaf.co_name) in IDLE_LEAVES:
            STATE["idle_samples"] += 1
            continue
        STATE["busy_samples"] += 1
        stack: list[str] = []
        cursor = frame
        while cursor is not None and len(stack) < 60:
            stack.append(_frame_key(cursor))
            cursor = cursor.f_back
        STATE["leaf"][stack[0]] += 1
        for name in set(stack):
            STATE["inclusive"][name] += 1
        STATE["stacks"][";".join(reversed(stack[:25]))] += 1


def _dump(index: int) -> None:
    def top(counter: collections.Counter[str], n: int = 60) -> list[tuple[str, int]]:
        return counter.most_common(n)

    out = {
        "pid": os.getpid(),
        "events": dict(STATE["events"]),
        "write_paths": top(STATE["write_paths"]),
        "write_opens_total": sum(STATE["write_paths"].values()),
        "read_paths": top(STATE["read_paths"]),
        "read_opens_total": sum(STATE["read_paths"].values()),
        "renames": top(STATE["renames"]),
        "removes": top(STATE["removes"]),
        "mkdirs": top(STATE["mkdirs"]),
        "spawns": top(STATE["spawns"]),
        "fsync": STATE["fsync"],
        "fdatasync": STATE["fdatasync"],
        "busy_samples": STATE["busy_samples"],
        "idle_samples": STATE["idle_samples"],
        "leaf": top(STATE["leaf"], 80),
        "inclusive": top(STATE["inclusive"], 120),
        "stacks": top(STATE["stacks"], 40),
    }
    (CTL / f"dump-{index}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


def _control_loop() -> None:
    own = threading.get_ident()
    index = 0
    while True:
        if (CTL / "dump").exists():
            (CTL / "dump").unlink()
            _dump(index)
            index += 1
            _reset()
        if (CTL / "start").exists():
            _sample(own)
            time.sleep(SAMPLE_S)
        else:
            time.sleep(0.05)


def _after_fork_in_child() -> None:
    threading.Thread(target=_control_loop, name="phase1-instrument", daemon=True).start()


def main() -> int:
    CTL.mkdir(parents=True, exist_ok=True)
    sys.addaudithook(_audit)
    os.fsync = _fsync
    os.fdatasync = _fdatasync
    os.register_at_fork(after_in_child=_after_fork_in_child)
    sys.argv = ["claude-hooks-daemon", *sys.argv[2:]]
    from claude_code_hooks_daemon.daemon.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
