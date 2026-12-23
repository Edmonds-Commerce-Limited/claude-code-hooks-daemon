Origin: worktree s2-c8, ignored scratch file accept/probe_a1.py

```python
"""A1/A2 probe: merge a unit, run the daemon's own hygiene sweep, list what is left."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)
    return out.stdout.strip()


def unit(repo: Path, name: str, merge: bool) -> None:
    tree = repo / ".claude" / "worktrees" / name
    git(repo, "worktree", "add", "-q", "-b", name, str(tree), "main")
    (tree / f"{name}.txt").write_text(name + "\n", encoding="utf-8")
    git(tree, "add", ".")
    git(tree, "commit", "-q", "-m", f"work {name}")
    git(tree, "push", "-q", "-u", "origin", name)
    if merge:
        git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        git(repo, "push", "-q", "origin", "main")


def main(base: Path) -> None:
    remote = base / "remote.git"
    repo = base / "repo"
    git(base, "init", "-q", "--bare", "-b", "main", str(remote))
    git(base, "clone", "-q", str(remote), str(repo))
    for key, val in (("user.name", "t"), ("user.email", "t@example.com")):
        git(repo, "config", key, val)
    (repo / ".gitignore").write_text(".claude/worktrees/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "root")
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    unit(repo, "agent-merged", merge=True)
    unit(repo, "agent-unmerged", merge=False)
    git(repo, "branch", "name-only-match")
    print("BEFORE remote:\n" + git(repo, "ls-remote", "--refs", "origin"))
    print("BEFORE worktrees:\n" + git(repo, "worktree", "list"))
    all_before = git(repo, "for-each-ref", "--format=%(refname)")
    config = BranchesConfig.model_validate({"default": "main"})
    if len(sys.argv) > 2 and sys.argv[2] == "aged":
        from claude_code_hooks_daemon.core import branch_handover, idle_agent_worktrees

        # Simulates the one-hour worktree grace having elapsed.
        branch_handover.WORKTREE_GRACE_SECONDS = 0.0
        idle_agent_worktrees.WORKTREE_GRACE_SECONDS = 0.0
    removal = sweep_handed_over(repo, config, pr_lookup=lambda _r: frozenset())
    print("REMOVAL:", removal)
    print("AFTER remote:\n" + git(repo, "ls-remote", "--refs", "origin"))
    print("AFTER refs:\n" + git(repo, "for-each-ref", "--format=%(refname)"))
    print("AFTER worktrees:\n" + git(repo, "worktree", "list"))
    new = set(git(repo, "for-each-ref", "--format=%(refname)").splitlines()) - set(
        all_before.splitlines()
    )
    print("NEW REFS created by the sweep:", sorted(new))


main(Path(sys.argv[1]))

```
