#!/usr/bin/env python3
"""The relay's own RSS, free of the fork-from-Python inflation in ``wait4``'s ``ru_maxrss``.

Plan 00658 Task 1.6. A stub socket accepts the relay's connection and holds the response
back; while the relay blocks on it, its ``/proc/<pid>/status`` is read. The median of N runs
is reported, with the binary's size and, for comparison, the RSS of a bare ``bash`` (the
forwarder that runs the relay today), read by bash itself with builtins only.

No daemon is involved: the stub socket lives in a private temporary directory.

Usage:
    python scripts/perf/relay_rss.py OUT.json [--samples N] [--relay PATH]

``--relay`` defaults to ``HOOKS_DAEMON_RELAY_BINARY``, then the main checkout's
``untracked/bin/hooks-relay``.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Final

try:
    from perf_common import PROC_ROOT, main_checkout, parse_keyed, resolve_relay
except ModuleNotFoundError:
    # Loaded by file path (importlib in tests): prime this script's own directory so the
    # shared sibling module resolves, then import for real.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf_common import PROC_ROOT, main_checkout, parse_keyed, resolve_relay

__all__ = ["resolve_relay"]

RELAY_FIELDS: Final[tuple[str, ...]] = ("VmRSS", "VmHWM", "VmPeak", "VmSize", "RssAnon", "RssFile")
BASH_FIELDS: Final[tuple[str, ...]] = ("VmRSS", "VmHWM")
DEFAULT_SAMPLES: Final[int] = 30
RELAY_TIMEOUT_MS: Final[str] = "10000"
CHILD_TIMEOUT_S: Final[float] = 10.0
SETTLE_S: Final[float] = 0.02
RECV_BYTES: Final[int] = 65536
STUB_REQUEST: Final[bytes] = b'{"hook_event_name":"PreToolUse"}'
STUB_REPLY: Final[bytes] = b"{}"
BASH_SELF_STATUS: Final[str] = (
    'while IFS= read -r l; do case $l in VmRSS*|VmHWM*) echo "$l";; esac; done < /proc/$$/status'
)


def summarise_readings(readings: list[dict[str, int]]) -> dict[str, float]:
    """The median of each relay field over ``readings``.

    Raises:
        ValueError: If there are no readings or one lacks a field.
    """
    if not readings:
        raise ValueError("no readings to summarise")
    for field in RELAY_FIELDS:
        if any(field not in reading for reading in readings):
            raise ValueError(f"a reading lacks {field}")
    return {field: statistics.median(r[field] for r in readings) for field in RELAY_FIELDS}


def parse_bash_status(text: str) -> dict[str, int]:
    """VmRSS and VmHWM from the lines bash printed about itself."""
    return parse_keyed(text, BASH_FIELDS)


def accept_with_timeout(server: socket.socket, timeout: float) -> socket.socket:
    """The next connection on ``server``, waiting at most ``timeout`` seconds.

    Raises:
        RuntimeError: If nothing connected in time.
    """
    server.settimeout(timeout)
    try:
        conn, _ = server.accept()
    except TimeoutError as exc:
        raise RuntimeError(f"the relay never connected within {timeout} s") from exc
    conn.settimeout(timeout)
    return conn


def read_relay_while_blocked(relay: Path, sock_path: str, server: socket.socket) -> dict[str, int]:
    """One relay run: its status fields read while the stub holds the reply back."""
    proc = subprocess.Popen(  # nosec B603 - argv list, no shell
        [str(relay), sock_path, "--no-fallback", "--timeout-ms", RELAY_TIMEOUT_MS],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        conn = accept_with_timeout(server, CHILD_TIMEOUT_S)
    except RuntimeError as exc:
        # Our own child never connected: end it so no relay is left behind, then report.
        proc.kill()
        _, stderr = proc.communicate(timeout=CHILD_TIMEOUT_S)
        raise RuntimeError(f"relay {relay} never connected: {stderr[-500:]!r}") from exc
    if proc.stdin is None:
        raise RuntimeError("the relay has no stdin pipe")
    proc.stdin.write(STUB_REQUEST)
    proc.stdin.close()
    while conn.recv(RECV_BYTES):
        continue
    time.sleep(SETTLE_S)
    reading = parse_keyed((PROC_ROOT / str(proc.pid) / "status").read_text("ascii"), RELAY_FIELDS)
    conn.sendall(STUB_REPLY)
    conn.close()
    proc.wait(timeout=CHILD_TIMEOUT_S)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()
    return reading


def measure(relay: Path, samples: int) -> dict[str, object]:
    """Median relay RSS over ``samples`` runs, plus the binary size and bare bash's RSS."""
    with tempfile.TemporaryDirectory(prefix="relay-rss-") as tmp:
        sock_path = str(Path(tmp) / "stub.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(sock_path)
            server.listen(1)
            readings = [read_relay_while_blocked(relay, sock_path, server) for _ in range(samples)]
    bash = subprocess.run(  # nosec B603 B607 - fixed argv, builtins only
        ["bash", "-c", BASH_SELF_STATUS],
        capture_output=True,
        text=True,
        check=True,
        timeout=CHILD_TIMEOUT_S,
    )
    return {
        "relay": str(relay),
        "relay_kib_median": summarise_readings(readings),
        "relay_samples": samples,
        "relay_binary_bytes": relay.stat().st_size,
        "bash_self_kib": parse_bash_status(bash.stdout),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="The relay's own RSS against a stub socket.")
    parser.add_argument("out", type=Path, help="JSON file to write")
    parser.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    parser.add_argument("--relay", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parser().parse_args(argv)
    if args.samples <= 0:
        raise SystemExit("--samples must be positive")
    relay = resolve_relay(args.relay, os.environ, main_checkout(Path.cwd()))
    result = measure(relay, args.samples)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
