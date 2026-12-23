Origin: worktree agent-a7b86f63, ignored scratch file timing/time_retire.py. Task 2.6: times a dry-run retire, cold then warm, on a fixture root of N sibling entries (#1051).

```python
"""Time a dry-run retire on a fixture root of N sibling entries (first run cold, second warm)."""
import os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, os.getcwd())
from tests.support.scratch_tree import build_git_project
from claude_code_hooks_daemon.core.scratch_retire import retire_entries

N = int(sys.argv[1])
SESSION = "s-20200101T000000Z-aaaaaaaa"
OTHER = "s-20190101T000000Z-cccccccc"
with tempfile.TemporaryDirectory() as base:
    gp = build_git_project(Path(base))
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    for i in range(N):
        for leaf in ("a.log", "sub/b.log", "sub/deep/c.log", "sub/deep/d/e.log"):
            gp.tree.file(f"{OTHER}/e{i:04d}/{leaf}", b"noise\n", mtime=time.time() - 86400)
    gp.tree.file(f"{SESSION}/done.log", b"noise\n", mtime=time.time() - 86400)
    for label in ("cold", "warm"):
        start = time.monotonic()
        r = retire_entries(gp.project, gp.tree.root / SESSION, ["done.log"], dry_run=True,
                           process_cwds=lambda: {1: Path("/elsewhere")})
        print(f"N={N} {label}: {time.monotonic() - start:.2f}s {r.lines[0].text}")
    from claude_code_hooks_daemon.core.scratch_apply import ScratchSources, project_config
    from claude_code_hooks_daemon.core.scratch_retire import judge_scratch_root
    src = ScratchSources(repo=gp.project, config=project_config(gp.project), budget_seconds=600.0,
        max_inodes=10_000_000, scandir=os.scandir, wall_clock=time.time, budget_clock=time.monotonic,
        process_cwds=lambda: {1: Path("/elsewhere")}, git_runner=None, classify_young_repos=True,
        retiring=True, priority_session=SESSION)
    start = time.monotonic()
    judge_scratch_root(src)
    print(f"N={N} whole-root classification (before #1051): {time.monotonic() - start:.2f}s")
```
