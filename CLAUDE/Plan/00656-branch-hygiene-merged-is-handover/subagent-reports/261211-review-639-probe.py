"""Probe PR 639: fresh branch removal and a stale remote-tracking holder."""

import pathlib
import subprocess
import sys
import tempfile

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import handed_over, remove_handed_over


def g(cwd: pathlib.Path, *args: str) -> str:
    """Run git and return stdout."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def ident(repo: pathlib.Path) -> None:
    """Set a commit identity."""
    g(repo, "config", "user.email", "t@t")
    g(repo, "config", "user.name", "t")


base = pathlib.Path(tempfile.mkdtemp(dir=sys.argv[1]))
bare = base / "r.git"
g(base, "init", "--bare", "-b", "main", str(bare))
w = base / "w"
g(base, "clone", str(bare), str(w))
ident(w)
(w / "f").write_text("1")
g(w, "add", "f")
g(w, "commit", "-m", "i")
g(w, "push", "-u", "origin", "main")
g(w, "remote", "set-head", "origin", "--auto")
cfg = BranchesConfig(default="main")
# Scenario 1: an agent just created its branch and clean worktree; no commit yet.
g(w, "worktree", "add", "-b", "fresh-agent", str(base / "wt"), "main")
# Scenario 2: local-only feat-a held by origin/feat-b; another clone deletes feat-b.
g(w, "checkout", "-b", "feat-b")
(w / "b").write_text("b")
g(w, "add", "b")
g(w, "commit", "-m", "b")
work = g(w, "rev-parse", "HEAD")
g(w, "branch", "feat-a")
g(w, "push", "origin", "feat-b")
g(w, "checkout", "main")
g(w, "branch", "-D", "feat-b")  # the holder exists here only as origin/feat-b
other = base / "o"
g(base, "clone", str(bare), str(other))
g(other, "push", "origin", "--delete", "feat-b")
found = handed_over(w, cfg, "main")
print("handed:", [(x.name, x.holder) for x in found])
print("removed:", remove_handed_over(w, cfg, "main", found))
print("remote refs holding feat-a work:", g(bare, "branch", "--contains", work) or "NONE")
print("local refs holding feat-a work:", g(w, "branch", "--contains", work) or "NONE")
g(w, "fetch", "--prune")
print("after fetch --prune, refs holding it:", g(w, "branch", "-a", "--contains", work) or "NONE")
print("fresh worktree still exists:", (base / "wt").exists())

