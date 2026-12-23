Origin: worktree plugin-system-design, ignored scratch file tm/attribute_diff.py

```python
"""Scratch: start->warm growth of a 10-frame pair, grouped by the nearest non-import frame's file."""

import collections
import sys
import tracemalloc

SKIP = ("<frozen", "importlib", "<string>", "<unknown>", "dataclasses.py", "/abc.py", "typing.py",
        "enum.py", "functools.py", "tracemalloc.py")


def group(path: str) -> collections.Counter[str]:
    snap = tracemalloc.Snapshot.load(path)
    out: collections.Counter[str] = collections.Counter()
    for tr in snap.traces:
        name = "?"
        for frame in tr.traceback:
            if any(s in frame.filename for s in SKIP):
                continue
            f = frame.filename
            name = f.split("/src/claude_code_hooks_daemon/", 1)[-1].split("site-packages/", 1)[-1]
            name = name.split("/python3.13/", 1)[-1]
            break
        out[name] += tr.size
    return out


a, b = group(sys.argv[1]), group(sys.argv[2])
diff = {k: b[k] - a[k] for k in set(a) | set(b)}
for name, d in sorted(diff.items(), key=lambda kv: -kv[1])[:25]:
    print(f"{d / 1e3:9.1f} KB  {name}")
print(f"total {sum(diff.values()) / 1e6:.2f} MB")

```
