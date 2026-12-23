Origin: worktree s2-c8, ignored scratch file accept/probe_a6c.py

```python
"""A6c probe: a nested foreign clone is not counted in, or acted on by, this project's pools."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_handover, idle_agent_worktrees
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)
    return out.stdout.strip()


def ident(repo: Path) -> None:
    for key, val in (("user.name", "t"), ("user.email", "t@example.com")):
        git(repo, "config", key, val)


def main(base: Path) -> None:
    remote = base / "remote.git"
    repo = base / "repo"
    git(base, "init", "-q", "--bare", "-b", "main", str(remote))
    git(base, "clone", "-q", str(remote), str(repo))
    ident(repo)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".claude/worktrees/\nvendor/\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "root")
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    # A foreign project cloned inside the project, once as a plain subdirectory and once
    # where an agent worktree would live.
    foreign_remote = base / "foreign.git"
    git(base, "init", "-q", "--bare", "-b", "main", str(foreign_remote))
    seed = base / "seed"
    git(base, "clone", "-q", str(foreign_remote), str(seed))
    ident(seed)
    (seed / "f.txt").write_text("f\n", encoding="utf-8")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "foreign root")
    git(seed, "push", "-q", "-u", "origin", "main")
    for where in (repo / "vendor" / "foreign", repo / ".claude" / "worktrees" / "agent-foreign"):
        where.parent.mkdir(parents=True, exist_ok=True)
        git(base, "clone", "-q", str(foreign_remote), str(where))
        ident(where)
        for n in range(4):
            git(where, "switch", "-q", "-c", f"foreign-work-{n}", "main")
            (where / f"w{n}.txt").write_text("w\n", encoding="utf-8")
            git(where, "add", ".")
            git(where, "commit", "-q", "-m", f"w{n}")
    config = BranchesConfig.model_validate({"default": "main"})
    pools = read_pools(repo, config)
    print("POOL COUNTS:", {pool.name: len(items) for pool, items in pools.groups.items()})
    before = {p: git(p, "for-each-ref", "--format=%(refname) %(objectname)") for p in
              (repo / "vendor" / "foreign", repo / ".claude" / "worktrees" / "agent-foreign")}
    branch_handover.WORKTREE_GRACE_SECONDS = 0.0
    idle_agent_worktrees.WORKTREE_GRACE_SECONDS = 0.0
    removal = sweep_handed_over(repo, config, pr_lookup=lambda _r: frozenset())
    print("SWEEP:", removal)
    after = {p: git(p, "for-each-ref", "--format=%(refname) %(objectname)") for p in before}
    print("foreign clones untouched:", before == after, [p.exists() for p in before])
    print("OPEN pool:", [w.name for w in pools.groups[Pool.OPEN]])


main(Path(sys.argv[1]))

```
