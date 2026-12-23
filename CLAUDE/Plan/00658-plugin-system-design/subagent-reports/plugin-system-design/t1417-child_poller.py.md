Origin: worktree plugin-system-design, ignored scratch file t1417/child_poller.py

```python
"""Poll /proc for children of the bench daemon (matched by its --project-root) and log them."""

import sys
import time
from pathlib import Path

MARK = sys.argv[1]
DURATION = float(sys.argv[2])
seen: dict[int, str] = {}
end = time.monotonic() + DURATION
daemon_pids: set[int] = set()
while time.monotonic() < end:
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            ppid = int((proc / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
            continue
        pid = int(proc.name)
        if MARK in cmd and "daemon.cli" in cmd and "start" in cmd:
            daemon_pids.add(pid)
        if ppid in daemon_pids and pid not in seen:
            seen[pid] = cmd[:300]
            print(f"{time.strftime('%H:%M:%S')} child {pid} of {ppid}: {cmd[:300]}", flush=True)
    time.sleep(0.02)
print("daemons", sorted(daemon_pids), "children", len(seen), flush=True)

```
