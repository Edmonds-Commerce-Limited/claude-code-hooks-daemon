Origin: worktree agent-afa140ea, ignored scratch file red/measure.py. Task 2.6: counts the directory scans of a retire with and without pointer records, for N unrelated entries (#1051).

```python
import os, sys, tempfile, time
from pathlib import Path
from unittest import mock
sys.path.insert(0, os.getcwd())
from tests.unit.core import test_scratch_retire_records_00671 as t
from tests.support.scratch_tree import build_git_project
from claude_code_hooks_daemon.core import scratch_retire
from claude_code_hooks_daemon.core.scratch_pointer_records import PointerRecords

class NoLookup(PointerRecords):
    def lookup(self, *a, **k):
        return None

def run(count, live):
    base = Path(tempfile.mkdtemp(dir=sys.argv[1]))
    gp = build_git_project(base)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    t._unrelated(gp, count)
    gp.tree.file(f"{t._SESSION}/done.log", b"noise\n", mtime=time.time() - 86400)
    cls = NoLookup if live else PointerRecords
    with mock.patch.object(scratch_retire, "PointerRecords", cls):
        t._retire(gp, "done.log")
        scans = []
        def counting(path):
            scans.append(path); return os.scandir(path)
        n = [0]
        real = os.lstat
        def lst(*a, **k):
            n[0] += 1; return real(*a, **k)
        from claude_code_hooks_daemon.core import scratch_pointer_records as spr
        orig = spr.PointerRecord.matches
        def m(self, root, now, lstat=os.lstat):
            return orig(self, root, now, lst)
        with mock.patch("os.lstat", lst), mock.patch.object(spr.PointerRecord, "matches", m):
            t._retire(gp, "done.log", scandir=counting)
    return len(scans), n[0]

for live in (True, False):
    for c in (3, 30):
        print("live" if live else "records", c, run(c, live))
```
