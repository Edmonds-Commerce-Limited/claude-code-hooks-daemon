#!/usr/bin/env python3
"""The relay's own RSS, free of the fork-from-Python inflation that wait4's ru_maxrss carries.

A stub socket accepts the relay's connection and holds the response back; while the relay
blocks on it, its /proc/<pid>/status is read (VmRSS, VmHWM). The same is done for the bash
forwarder, which execs the relay: the reading is taken after the exec, so for bash's own
peak a `bash -c` that prints its status is also recorded.

Usage: relay_rss.py <out.json> [N]
"""

from __future__ import annotations

import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RELAY = "/workspace/untracked/bin/hooks-relay"
FIELDS = ("VmRSS", "VmHWM", "VmPeak", "VmSize", "RssAnon", "RssFile")


def status(pid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
        key, _, value = line.partition(":")
        if key in FIELDS:
            out[key] = int(value.split()[0])
    return out


def one(sock_path: str, server: socket.socket) -> dict[str, int]:
    proc = subprocess.Popen(
        [RELAY, sock_path, "--no-fallback", "--timeout-ms", "10000"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    conn, _ = server.accept()
    if proc.stdin is None:
        raise RuntimeError("no stdin")
    proc.stdin.write(b'{"hook_event_name":"PreToolUse"}')
    proc.stdin.close()
    while conn.recv(65536):
        continue
    time.sleep(0.02)
    reading = status(proc.pid)
    conn.sendall(b"{}")
    conn.close()
    proc.wait(timeout=10)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()
    return reading


def main() -> int:
    out = Path(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    with tempfile.TemporaryDirectory(prefix="relay-rss-") as tmp:
        sock_path = os.path.join(tmp, "stub.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(sock_path)
        server.listen(1)
        readings = [one(sock_path, server) for _ in range(n)]
        server.close()
    builtin_only = 'while IFS= read -r l; do case $l in VmRSS*|VmHWM*) echo "$l";; esac; done < /proc/$$/status'
    bash = subprocess.run(["bash", "-c", builtin_only], capture_output=True, text=True, check=True)
    result = {
        "relay": {k: statistics.median(r[k] for r in readings) for k in FIELDS},
        "relay_samples": n,
        "relay_binary_bytes": os.path.getsize(RELAY),
        "bash_self_status": bash.stdout.split("\n"),
    }
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
