Origin: worktree s2-accept, ignored scratch file safety/probe_prune.py

```python
"""Probe: does automatic prune of a truly-gone registration orphan commits only its HEAD held?"""
import shutil, subprocess, sys, tempfile
from pathlib import Path
from claude_code_hooks_daemon.core.branch_hygiene_runner import prune_stale_registrations
from claude_code_hooks_daemon.core.worktree_side import classify_worktrees

def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)

base = Path(tempfile.mkdtemp(prefix="prune-", dir=sys.argv[1]))
repo = base / "repo"; repo.mkdir()
git(repo, "init", "-q", "-b", "main"); git(repo, "config", "user.email", "p@x.invalid"); git(repo, "config", "user.name", "p")
(repo / "a").write_text("a\n"); git(repo, "add", "a"); git(repo, "commit", "-qm", "base")
wt = repo / "untracked" / "worktrees" / "det"
print(git(repo, "worktree", "add", "-q", "--detach", str(wt)).stderr.strip())
(wt / "b").write_text("work\n"); git(wt, "add", "b"); git(wt, "commit", "-qm", "only on detached HEAD")
sha = git(wt, "rev-parse", "HEAD").stdout.strip()
shutil.rmtree(wt)
print("sides before:", [(str(i.record.path.name), i.side.name) for i in classify_worktrees(repo)[1:]])
pruned = prune_stale_registrations(repo)
print("pruned:", pruned)
print("worktree list:", git(repo, "worktree", "list").stdout.strip().splitlines())
unreach = git(repo, "fsck", "--unreachable", "--no-reflogs").stdout
print("commit", sha[:12], "unreachable after prune:", sha in unreach)

```
