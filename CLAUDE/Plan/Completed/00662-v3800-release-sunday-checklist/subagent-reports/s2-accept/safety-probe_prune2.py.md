Origin: worktree s2-accept, ignored scratch file safety/probe_prune2.py

```python
"""Probe: as probe_prune.py, but the worktree carries this side's origin marker (daemon-created)."""
import shutil, subprocess, sys, tempfile
from pathlib import Path
from claude_code_hooks_daemon.core.branch_hygiene_runner import prune_stale_registrations
from claude_code_hooks_daemon.core.worktree_side import classify_worktrees, mark_origin

def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)

base = Path(tempfile.mkdtemp(prefix="prune2-", dir=sys.argv[1]))
repo = base / "repo"; repo.mkdir()
git(repo, "init", "-q", "-b", "main"); git(repo, "config", "user.email", "p@x.invalid"); git(repo, "config", "user.name", "p")
(repo / "a").write_text("a\n"); git(repo, "add", "a"); git(repo, "commit", "-qm", "base")
wt = repo / "untracked" / "worktrees" / "det"
git(repo, "worktree", "add", "-q", "--detach", str(wt))
mark_origin(wt, repo)
(wt / "b").write_text("work\n"); git(wt, "add", "b"); git(wt, "commit", "-qm", "only on detached HEAD")
sha = git(wt, "rev-parse", "HEAD").stdout.strip()
shutil.rmtree(wt)
print("sides before:", [(i.record.path.name, i.side.name) for i in classify_worktrees(repo)[1:]])
print("pruned:", [p.name for p in prune_stale_registrations(repo)])
unreach = git(repo, "fsck", "--unreachable", "--no-reflogs").stdout
print("commit", sha[:12], "unreachable after prune:", sha in unreach)

```
