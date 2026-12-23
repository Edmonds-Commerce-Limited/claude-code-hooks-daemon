Origin: worktree plugin-system-design, ignored scratch file tm/attribute.py

```python
"""Scratch: attribute a 10-frame snapshot's memory to packages by the nearest non-importlib frame."""

import collections
import sys
import tracemalloc

snap = tracemalloc.Snapshot.load(sys.argv[1])
snap = snap.filter_traces([tracemalloc.Filter(False, tracemalloc.__file__)])
SKIP = ("<frozen", "importlib", "<string>", "<unknown>", "dataclasses.py", "abc", "typing.py",
        "enum.py", "functools.py")
by_pkg: collections.Counter[str] = collections.Counter()
total = 0
for tr in snap.traces:
    total += tr.size
    name = "?"
    for frame in tr.traceback:  # most recent first
        f = frame.filename
        if any(s in f for s in SKIP):
            continue
        if "/src/claude_code_hooks_daemon/" in f:
            name = "daemon/" + f.split("/src/claude_code_hooks_daemon/", 1)[1].split("/")[0]
        elif "site-packages/" in f:
            name = "3p/" + f.split("site-packages/", 1)[1].split("/")[0]
        elif "/python3.13/" in f:
            name = "stdlib/" + f.split("/python3.13/", 1)[1].split("/")[0]
        else:
            name = f[-60:]
        break
    by_pkg[name] += tr.size
print(f"total {total / 1e6:.1f} MB")
for name, size in by_pkg.most_common(int(sys.argv[2]) if len(sys.argv) > 2 else 20):
    print(f"{size / 1e6:7.2f} MB  {name}")

```
