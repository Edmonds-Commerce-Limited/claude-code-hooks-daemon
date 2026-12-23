Origin: worktree relay-direct, ignored scratch file hs3-design/scoped.py

```python
"""Throwaway: the existing verify, run unchanged but rooted at one subtree of a warm index."""

from __future__ import annotations

import importlib
import os
import statistics
import sys
import time

sys.path.insert(0, sys.argv[1] + "/src")
link_index = importlib.import_module("claude_code_hooks_daemon.utils.link_index")
ROOT = os.path.normpath(sys.argv[2])

idx = link_index.build_link_index(ROOT)
idx.age_for_tests(seconds=3600)
full = dict(idx._listings)


def run(scope: str) -> tuple[float, int, int]:
    times = []
    links = 0
    for _ in range(7):
        idx._listings = dict(full)
        idx.root = scope
        t = time.perf_counter()
        result = idx.verify()
        times.append((time.perf_counter() - t) * 1000)
        links = len(result.value.links)
    dirs = sum(1 for p in full if p == scope or p.startswith(scope + "/"))
    return statistics.median(times), dirs, links


for sub in (".", "src", "tests", "CLAUDE", ".claude", "untracked"):
    scope = os.path.normpath(os.path.join(ROOT, sub))
    ms, dirs, links = run(scope)
    print(f"scope {sub:10s} dirs={dirs:6d} links={links:3d} verify={ms:7.2f} ms")

```
