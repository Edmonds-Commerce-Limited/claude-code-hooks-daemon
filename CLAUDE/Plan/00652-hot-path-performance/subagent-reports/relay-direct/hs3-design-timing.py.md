Origin: worktree relay-direct, ignored scratch file hs3-design/timing.py

```python
"""Throwaway timing for the hot spot 3 narrowing design. Read-only; prints counts and times only."""

from __future__ import annotations

import importlib
import os
import statistics
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, sys.argv[1] + "/src")
link_index = importlib.import_module("claude_code_hooks_daemon.utils.link_index")

ROOT = os.path.normpath(sys.argv[2])
SUB = os.path.join(ROOT, sys.argv[3]) if len(sys.argv) > 3 else None
N = 7
ERRORS = [0]


def timed(fn, n=N):
    out = []
    r = None
    for _ in range(n):
        t = time.perf_counter()
        r = fn()
        out.append((time.perf_counter() - t) * 1000)
    return statistics.median(out), r


def list_one(p):
    kids, links = [], 0
    try:
        with os.scandir(p) as it:
            for e in it:
                if e.is_symlink():
                    links += 1
                elif e.is_dir(follow_symlinks=False):
                    kids.append(e.path)
    except OSError:
        ERRORS[0] += 1
    return kids, links


def walk_scandir(root, lstat_first=False):
    dirs = links = 0
    q = deque([root])
    while q:
        p = q.popleft()
        if lstat_first:
            os.lstat(p)
        dirs += 1
        kids, n = list_one(p)
        links += n
        q.extend(kids)
    return dirs, links


def lstat_only(paths):
    for p in paths:
        os.lstat(p)
    return len(paths)


def walk_parallel(root, workers):
    dirs = links = 0
    frontier = [root]
    with ThreadPoolExecutor(workers) as ex:
        while frontier:
            nxt = []
            for kids, n in ex.map(list_one, frontier):
                nxt.extend(kids)
                links += n
            dirs += len(frontier)
            frontier = nxt
    return dirs, links


def main():
    print(f"root={ROOT} load={os.getloadavg()[0]:.2f}")
    _, (d, l) = timed(lambda: walk_scandir(ROOT), 3)
    print(f"dirs={d} links={l}")
    idx = link_index.build_link_index(ROOT)
    idx.age_for_tests(seconds=3600)
    ms_v, r = timed(lambda: idx.verify())
    print(f"A current warm verify: {ms_v:.1f} ms complete={r.complete} links={len(r.value.links)}")
    paths = list(idx._listings)
    print(f"B lstat of every stored dir alone: {timed(lambda: lstat_only(paths))[0]:.1f} ms")
    print(f"C fresh walk lstat+scandir: {timed(lambda: walk_scandir(ROOT, True))[0]:.1f} ms")
    print(f"D fresh walk scandir only (d_type): {timed(lambda: walk_scandir(ROOT))[0]:.1f} ms")
    for w in (2, 4, 8):
        print(f"E fresh parallel walk x{w}: {timed(lambda: walk_parallel(ROOT, w))[0]:.1f} ms")
    if SUB:
        ms_s, (sd, sl) = timed(lambda: walk_scandir(SUB))
        print(f"F scoped fresh walk of {sys.argv[3]}: {ms_s:.2f} ms dirs={sd} links={sl}")
    print(f"listing errors={ERRORS[0]}")


main()

```
