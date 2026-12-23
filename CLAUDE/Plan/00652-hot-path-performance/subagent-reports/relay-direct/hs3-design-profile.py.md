Origin: worktree relay-direct, ignored scratch file hs3-design/profile.py

```python
"""Throwaway: where the warm verify spends its time, and how many directories each top-level subtree holds."""

from __future__ import annotations

import cProfile
import importlib
import os
import pstats
import statistics
import sys
import time

sys.path.insert(0, sys.argv[1] + "/src")
link_index = importlib.import_module("claude_code_hooks_daemon.utils.link_index")
ROOT = os.path.normpath(sys.argv[2])

idx = link_index.build_link_index(ROOT)
idx.age_for_tests(seconds=3600)
idx.verify()

counts: dict[str, int] = {}
for path in idx._listings:
    rel = os.path.relpath(path, ROOT)
    top = rel.split(os.sep)[0] if rel != "." else "."
    counts[top] = counts.get(top, 0) + 1
print("dirs per top-level entry (largest 8):")
for top, n in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
    print(f"  {n:6d}  {top}")

# Simulated scoped verify: same per-directory check (lstat + identity compare) over one subtree's stored dirs.
def scoped(prefix: str) -> int:
    n = 0
    for path, listing in idx._listings.items():
        if path == prefix or path.startswith(prefix + "/"):
            st = os.lstat(path)
            if (st.st_dev, st.st_ino, st.st_ctime_ns) != listing.identity:
                n += 1
    return n


for sub in ("src", "tests", "CLAUDE"):
    prefix = os.path.join(ROOT, sub)
    if not os.path.isdir(prefix):
        continue
    times = []
    for _ in range(7):
        t = time.perf_counter()
        scoped(prefix)
        times.append((time.perf_counter() - t) * 1000)
    print(f"scoped check of {sub}: {statistics.median(times):.2f} ms (filter over all keys included)")

prof = cProfile.Profile()
prof.enable()
for _ in range(3):
    idx.verify()
prof.disable()
pstats.Stats(prof).sort_stats("tottime").print_stats(8)

```
