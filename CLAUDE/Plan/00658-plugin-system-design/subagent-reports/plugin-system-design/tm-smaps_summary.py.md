Origin: worktree plugin-system-design, ignored scratch file tm/smaps_summary.py

```python
"""Scratch, read-only: bucket a process's /proc smaps Rss by mapping kind."""

import collections
import sys

pid = sys.argv[1]
buckets: collections.Counter[str] = collections.Counter()
counts: collections.Counter[str] = collections.Counter()
current = "?"
with open(f"/proc/{pid}/smaps", encoding="ascii", errors="replace") as fh:
    for line in fh:
        parts = line.split()
        if not parts:
            continue
        if "-" in parts[0] and len(parts) >= 5 and not parts[0].endswith(":"):
            name = parts[5] if len(parts) > 5 else "[anon]"
            if name.startswith("/"):
                name = "file:" + ("python-lib" if "python3" in name else name.rsplit("/", 1)[-1])
            current = name
            counts[current] += 1
        elif parts[0] == "Rss:":
            buckets[current] += int(parts[1])
total = sum(buckets.values())
print(f"pid {pid} Rss total {total} KiB")
for name, kib in buckets.most_common(12):
    print(f"{kib:9d} KiB  {counts[name]:5d} maps  {name}")

```
