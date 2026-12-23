Origin: worktree relay-direct, ignored scratch file relay_direct_fallback_cost.py

```python
#!/usr/bin/env python3
"""Extra cost of the relay-direct command on a host with NO relay binary.

A trivial forwarder stands in for the bash forwarder, so only the added layer is measured:
`bash <fwd>` (today, no relay binary: the guard is a no-op) against the relay-direct
command with a missing binary (127) that then execs the same forwarder with --no-relay.

usage: relay_direct_fallback_cost.py <n> <sh>
"""
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from relay_direct_bench import RESPONSE, run_once

from claude_code_hooks_daemon.utils.hook_registration import (
    RelayDirectSpec,
    relay_direct_hook_command,
)

n, shell = int(sys.argv[1]), sys.argv[2]
with tempfile.TemporaryDirectory(prefix="fb-") as tmp:
    hooks = Path(tmp) / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "pre-tool-use").write_text(
        f"#!/bin/bash\ncat > /dev/null\nprintf '%s' '{RESPONSE.decode()}'\n", encoding="utf-8"
    )
    env = {
        "PATH": os.environ["PATH"],
        "CLAUDE_PROJECT_DIR": tmp,
        "HOOKS_DAEMON_RELAY_BINARY": f"{tmp}/no-such-relay",
    }
    today = 'bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/pre-tool-use'
    direct = relay_direct_hook_command(
        "pre-tool-use", RelayDirectSpec(untracked_dir="untracked", timeout_ms=30000)
    )
    for command in (today, direct):
        for _ in range(10):
            run_once(shell, command, env)
    wall: dict[str, list[float]] = {"today": [], "direct": []}
    cpu: dict[str, list[float]] = {"today": [], "direct": []}
    for _ in range(n):
        for name, command in (("today", today), ("direct", direct)):
            w, c = run_once(shell, command, env)
            wall[name].append(w)
            cpu[name].append(c)
    for name in wall:
        print(
            f"{name:7s} sh={shell} wall p50={statistics.median(wall[name]):.2f} "
            f"cpu p50={statistics.median(cpu[name]):.2f} ms"
        )
    print(
        f"extra cost on a host with no relay binary: wall p50="
        f"{statistics.median(wall['direct']) - statistics.median(wall['today']):.2f} "
        f"cpu p50={statistics.median(cpu['direct']) - statistics.median(cpu['today']):.2f} ms"
    )

```
