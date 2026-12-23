Origin: worktree relay-direct, ignored scratch file hs3-sec3/difftest.py

```python
"""Differential check of the C1 prototype: verify_under(S) == whole verify filtered to S.

Random trees with file, directory, dangling and looping links; random mutations
between rounds (create, remove, retarget, rmdir+mkdir at the same path, rename);
interleaved scoped and whole verifies on one index (merge write-back), inside and
outside the racy window. Then the latency case: many followed directory links to
distinct link-free subtrees.
"""

from __future__ import annotations

import os
import random
import shutil
import sys
import time
from pathlib import Path

import proto

from claude_code_hooks_daemon.utils import link_index as li
from claude_code_hooks_daemon.utils import link_reach as lr

BASE = Path(__file__).resolve().parent / "trees" / "diff"
REFUSED: list[str] = []


def dirs_of(root: Path) -> list[str]:
    out = []
    for path, names, _files in os.walk(root):
        out.append(path)
        names[:] = [n for n in names if not os.path.islink(os.path.join(path, n))]
    return out


def mutate(rng: random.Random, root: Path) -> None:
    ds = dirs_of(root)
    d = Path(rng.choice(ds))
    op = rng.randrange(6)
    name = f"n{rng.randrange(1000)}"
    try:
        if op == 0:
            (d / name).mkdir()
        elif op == 1:
            (d / name).symlink_to(rng.choice([*ds, "/nonexistent", str(d / name)]))
        elif op == 2:
            links = [e for e in os.scandir(d) if e.is_symlink()]
            if links:
                os.unlink(rng.choice(links).path)
        elif op == 3 and d != root:
            shutil.rmtree(d)
            d.mkdir()
            if rng.random() < 0.7:
                (d / "late").symlink_to(rng.choice(ds))
        elif op == 4 and d != root:
            dest = Path(rng.choice(ds)) / name
            if not str(dest).startswith(str(d) + "/"):
                os.rename(d, dest)
        elif op == 5:
            (d / name).write_text("x")
    except OSError as exc:
        REFUSED.append(type(exc).__name__)


def filtered(links: tuple[str, ...], scope: str) -> set[str]:
    return {link for link in links if lr._strictly_under(link, scope)}


def main(seed_count: int) -> None:
    mismatches = 0
    checks = 0
    for seed in range(seed_count):
        rng = random.Random(seed)
        if BASE.exists():
            shutil.rmtree(BASE)
        BASE.mkdir(parents=True)
        root = BASE
        for _ in range(25):
            mutate(rng, root)
        index = li.build_link_index(str(root))
        if rng.random() < 0.5:
            index.age_for_tests(seconds=3600)
        for _round in range(6):
            for _ in range(rng.randrange(1, 5)):
                mutate(rng, root)
            # Scoped first on a random scope (exercises merge), then whole as the oracle.
            proto.verify_under(index, rng.choice(dirs_of(root)))
            whole = index.verify()
            if rng.random() < 0.5:
                index.age_for_tests(seconds=3600)
            for s in dirs_of(root):
                scoped = proto.verify_under(index, s)
                checks += 1
                if scoped.complete != whole.complete:
                    continue
                if set(scoped.value.links) != filtered(whole.value.links, s):
                    mismatches += 1
                    print("MISMATCH", seed, s, set(scoped.value.links) ^ filtered(whole.value.links, s))
            fresh_whole = li.build_link_index(str(root)).verify()
            if set(fresh_whole.value.links) != set(index.verify().value.links):
                mismatches += 1
                print("MERGED INDEX != FRESH BUILD", seed)
    print(f"differential: {checks} scoped checks, {mismatches} mismatches, {len(REFUSED)} refused mutations")


def latency(links_count: int, subtree_dirs: int) -> None:
    root = BASE.parent / "lat"
    if root.exists():
        shutil.rmtree(root)
    (root / "src").mkdir(parents=True)
    for i in range(links_count):
        top = root / "big" / f"t{i}"
        for j in range(subtree_dirs):
            (top / f"d{j}").mkdir(parents=True)
        (root / "src" / f"l{i}").symlink_to(top)
    li.reset_link_indexes()
    li.link_scan_for(str(root))
    li.wait_for_link_index(60)
    li._indexes[str(root)].age_for_tests(seconds=3600)
    for label, cls in (("today", lr._Links), ("C1", proto.ScopedLinks)):
        proto.VERIFY_CALLS.clear()
        links = cls(str(root), time.monotonic() + lr.DEADLINE_SECONDS)
        start = time.monotonic()
        queue = [str(root / "src")]
        seen: set[str] = set()
        while queue:
            d = queue.pop(0)
            if os.path.realpath(d) in seen:
                continue
            seen.add(os.path.realpath(d))
            queue.extend(link for link in links.beneath(d) if os.path.isdir(link))
        took = (time.monotonic() - start) * 1000
        print(f"latency {label}: {links_count} dir links x {subtree_dirs} dirs: {took:.1f} ms, verifies={len(proto.VERIFY_CALLS)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 40)
    latency(int(sys.argv[2]) if len(sys.argv) > 2 else 200, 50)

```
