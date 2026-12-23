Origin: worktree plugin-system-design, ignored scratch file tm/intern_probe.py

```python
"""Scratch probe: are pathlib's interned path parts freed once the paths are dropped."""

import gc
import pathlib
import sys
import tracemalloc

print(sys.version.split()[0])
tracemalloc.start()
base = pathlib.PurePosixPath("p")
paths = [str(base / f"d{i // 50}" / f"f{i:07d}.py") for i in range(300000)]
built = tracemalloc.get_traced_memory()[0]
del paths
gc.collect()
after = tracemalloc.get_traced_memory()[0]
print("traced MB built", built / 1e6, "after del", after / 1e6)

```
