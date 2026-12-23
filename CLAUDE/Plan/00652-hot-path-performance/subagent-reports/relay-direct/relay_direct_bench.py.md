Origin: worktree relay-direct, ignored scratch file relay_direct_bench.py

```python
#!/usr/bin/env python3
"""Interleaved microbenchmark: today's bash hook command vs the relay-direct command.

Both run through `sh -c`, as Claude Code runs a hook command, against a stub daemon
that answers instantly, so the difference is the client side only.

usage: relay_direct_bench.py <project> <relay-binary> <n> <sh> [nobin]
"""
import json
import os
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

from claude_code_hooks_daemon.utils.hook_registration import (
    RelayDirectSpec,
    relay_direct_hook_command,
)

PAYLOAD = json.dumps(
    {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/x"}}
).encode()
RESPONSE = b'{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}'


def serve(sock_path: str) -> None:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(sock_path)
    listener.listen(64)
    while True:
        conn, _ = listener.accept()
        with conn:
            while conn.recv(65536):
                pass
            conn.sendall(RESPONSE)


def run_once(shell: str, command: str, env: dict[str, str]) -> tuple[float, float]:
    start = time.perf_counter()
    proc = subprocess.Popen(
        [shell, "-c", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(PAYLOAD)
    proc.stdin.close()
    out = proc.stdout.read()
    _, status, usage = os.wait4(proc.pid, 0)
    wall = (time.perf_counter() - start) * 1000
    proc.returncode = 0
    assert out == RESPONSE, out
    assert os.waitstatus_to_exitcode(status) == 0
    return wall, (usage.ru_utime + usage.ru_stime) * 1000


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def main() -> None:
    project = Path(sys.argv[1]).resolve()
    relay, n, shell = sys.argv[2], int(sys.argv[3]), sys.argv[4]
    host = Path("/proc/sys/kernel/hostname").read_text().strip().replace(" ", "-").lower()
    events = project / "untracked" / f"events-{host}"
    events.mkdir(parents=True, exist_ok=True)
    sock = events / "pre-tool-use.sock"
    sock.unlink(missing_ok=True)
    server = subprocess.Popen([sys.executable, __file__, "--serve", str(sock)])
    try:
        while not sock.exists():
            time.sleep(0.05)
        bin_dir = project / "untracked" / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "hooks-relay").write_bytes(Path(relay).read_bytes())
        (bin_dir / "hooks-relay").chmod(0o755)
        env = {"PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": str(project), "HOME": "/tmp"}
        today = 'bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/pre-tool-use'
        direct = relay_direct_hook_command(
            "pre-tool-use", RelayDirectSpec(untracked_dir="untracked", timeout_ms=30000)
        )
        paths = {"today": (today, env), "direct": (direct, env)}
        if len(sys.argv) > 5 and sys.argv[5] == "nobin":
            nobin = {**env, "HOOKS_DAEMON_RELAY_BINARY": str(project / "no-such-relay")}
            paths = {"today_nobin": (today, nobin), "direct_nobin": (direct, nobin)}
        for command, e in paths.values():
            for _ in range(10):
                run_once(shell, command, e)
        wall: dict[str, list[float]] = {k: [] for k in paths}
        cpu: dict[str, list[float]] = {k: [] for k in paths}
        for _ in range(n):
            for name, (command, e) in paths.items():
                w, c = run_once(shell, command, e)
                wall[name].append(w)
                cpu[name].append(c)
        for name in paths:
            print(
                f"{name:13s} sh={shell} n={n} wall p50={statistics.median(wall[name]):.2f} "
                f"p95={pct(wall[name], 0.95):.2f} cpu p50={statistics.median(cpu[name]):.2f} ms"
            )
        a, b = list(paths)
        print(
            f"saving        wall p50={statistics.median(wall[a]) - statistics.median(wall[b]):.2f}"
            f" cpu p50={statistics.median(cpu[a]) - statistics.median(cpu[b]):.2f} ms"
        )
    finally:
        server.terminate()
        sock.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        serve(sys.argv[2])
    else:
        main()

```
