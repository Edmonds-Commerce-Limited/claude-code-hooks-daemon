Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a6c.py

```python
"""A6c probe: nested foreign clones are not counted in, or acted on by, the project's pools."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_sweep import render_report, session_summary
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

BASE = Path(sys.argv[1])
SESSION = "probe-session"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def ident(repo: Path) -> None:
    for k, v in (("user.email", "p@example.com"), ("user.name", "p"), ("commit.gpgsign", "false")):
        git(repo, "config", k, v)


if BASE.exists():
    shutil.rmtree(BASE)
BASE.mkdir(parents=True)
remote = BASE / "remote.git"
git(BASE, "init", "-q", "--bare", "-b", "main", str(remote))
repo = BASE / "repo"
git(BASE, "clone", "-q", str(remote), str(repo))
ident(repo)
(repo / ".gitignore").write_text("vendor/\n.claude/worktrees/\nuntracked/\n")
git(repo, "checkout", "-q", "-b", "main")
git(repo, "add", ".gitignore")
git(repo, "commit", "-q", "-m", "root")
git(repo, "push", "-q", "-u", "origin", "main")
git(repo, "remote", "set-head", "origin", "main")
git(repo, "switch", "-q", "-c", "own-open")
git(repo, "commit", "-q", "--allow-empty", "-m", "own work")
git(repo, "switch", "-q", "main")

config = BranchesConfig.model_validate({"default": "main", "cleanup_after_merge": {"mode": "act"}})
pools_before = read_pools(repo, config).counts


def foreign(where: Path) -> str:
    """A clone of another repository, with a bare remote, merged and unmerged branches."""
    origin = BASE / f"foreign-{where.name}.git"
    git(BASE, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = BASE / f"seed-{where.name}"
    git(BASE, "clone", "-q", str(origin), str(seed))
    ident(seed)
    git(seed, "checkout", "-q", "-b", "main")
    git(seed, "commit", "-q", "--allow-empty", "-m", "foreign root")
    for name in ("merged-one", "merged-two", "unmerged"):
        git(seed, "switch", "-q", "-c", name, "main")
        git(seed, "commit", "-q", "--allow-empty", "-m", name)
        git(seed, "switch", "-q", "main")
    git(seed, "merge", "-q", "--no-ff", "-m", "m1", "merged-one")
    git(seed, "merge", "-q", "--no-ff", "-m", "m2", "merged-two")
    git(seed, "push", "-q", "origin", "main", "merged-one", "merged-two", "unmerged")
    where.parent.mkdir(parents=True, exist_ok=True)
    git(BASE, "clone", "-q", str(origin), str(where))
    for name in ("merged-one", "merged-two", "unmerged"):
        git(where, "branch", "-q", name, f"origin/{name}")
    git(where, "worktree", "add", "-q", str(BASE / f"fwt-{where.name}"), "merged-one")
    return snapshot(where, origin)


def snapshot(where: Path, origin: Path) -> str:
    return "\n".join(
        (
            git(where, "for-each-ref", "--format=%(refname) %(objectname)"),
            git(origin, "for-each-ref", "--format=%(refname) %(objectname)"),
            git(where, "worktree", "list", "--porcelain"),
        )
    )


places = [repo / "vendor" / "lib", repo / ".claude" / "worktrees" / "agent-x",
          repo / "untracked" / "repos" / "other"]
snaps = {p: foreign(p) for p in places}

pools_after = read_pools(repo, config)
print("pools before:", pools_before)
print("pools after: ", pools_after.counts)
names = {w.name for ws in pools_after.groups.values() for w in ws}
print("foreign names in pool groups:", sorted(names & {"merged-one", "merged-two", "unmerged"}))

inventory = build_inventory(repo, config, cache_path=None)
report = "\n".join([*session_summary(inventory, config, cap=5, new_session=True),
                    *render_report(inventory, config, cap=5)])
print("session-start report mentions a foreign branch:",
      any(n in report for n in ("merged-one", "merged-two", "unmerged")))

main_refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
runner = HygieneRunner(start=lambda job: job(), clock=lambda: time.monotonic())
runner.kick(repo, config, SESSION)
print("runner report:", runner.take_report(repo))
print("project refs unchanged:", git(repo, "for-each-ref",
                                     "--format=%(refname) %(objectname)") == main_refs)
for p in places:
    origin = BASE / f"foreign-{p.name}.git"
    print(f"foreign clone {p.relative_to(repo)} unchanged:", snapshot(p, origin) == snaps[p])

guard = BranchCreationGuardHandler()
guard._branches = BranchesConfig.model_validate(
    {"default": "main", "wip": {"cap": 1, "mode": "block", "creation_grace": 0}}
)
for p in places:
    event = {"tool_name": "Bash", "tool_input": {"command": "git switch -c new-thing"},
             "cwd": str(p), "session_id": SESSION}
    matched = guard.matches(event)
    print(f"creation inside {p.relative_to(repo)}:",
          guard.handle(event).decision.value if matched else "not judged")

```
