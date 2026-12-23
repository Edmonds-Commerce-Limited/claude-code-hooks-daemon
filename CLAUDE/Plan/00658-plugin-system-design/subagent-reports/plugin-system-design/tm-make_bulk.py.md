Origin: worktree plugin-system-design, ignored scratch file tm/make_bulk.py

```python
"""Scratch: fill a throwaway project's gitignored untracked/ with N small files, /workspace-sized."""

import sys
from pathlib import Path

root = Path(sys.argv[1]) / "untracked" / "bulk"
count = int(sys.argv[2])
per_dir = 100
for i in range(count):
    d = root / f"wt{i // 10000}" / "src" / f"pkg{(i // per_dir) % 100}" / f"mod{i // per_dir}"
    if i % per_dir == 0:
        d.mkdir(parents=True, exist_ok=True)
    (d / f"file_{i:06d}.py").write_text("x = 1\n", encoding="ascii")
print("made", count, "under", root)

```
