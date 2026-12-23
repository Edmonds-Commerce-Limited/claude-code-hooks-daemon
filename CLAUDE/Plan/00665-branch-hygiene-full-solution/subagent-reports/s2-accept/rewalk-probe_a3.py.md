Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a3.py

```python
"""A3 probe: the real SubagentStop guard over each end state, with the open pull request
record written by the runner's real record step from a gh stand-in."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_open_pr_record import (
    clear_open_pr_rows_cache,
    record_open_prs_for,
)
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY, ROUTE_KEY, TOUCHED_KEY
from claude_code_hooks_daemon.handlers.subagent_stop.branch_subagent_stop_guard import (
    BranchSubagentStopGuardHandler,
)

BASE = Path(sys.argv[1])
SESSION, AGENT = "probe-session", "probe-agent"
GH_OUT = Path(os.environ["FAKE_GH_OUT_FILE"])


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def fresh(name: str) -> tuple[Path, Path]:
    base = BASE / name
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    remote = base / "remote.git"
    git(base, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = base / "repo"
    git(base, "clone", "-q", str(remote), str(repo))
    for k, v in (("user.email", "p@example.com"), ("user.name", "p"), ("commit.gpgsign", "false")):
        git(repo, "config", k, v)
    (repo / ".git" / "info" / "exclude").write_text("untracked/\n")
    git(repo, "checkout", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    return repo, base / "untracked"


def agent_branch(repo: Path, name: str = "agent-work") -> None:
    git(repo, "switch", "-q", "-c", name)
    (repo / f"{name}.txt").write_text("x\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", f"work {name}")
    git(repo, "switch", "-q", "main")
    git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:{AGENT}")
    git(repo, "config", f"branch.{name}.{CREATOR_KEY}", f"{SESSION}:{AGENT}")
    git(repo, "config", f"branch.{name}.{ROUTE_KEY}", "switch")


def gh_says(rows: list[dict[str, object]]) -> None:
    GH_OUT.write_text(json.dumps(rows))
    clear_open_pr_rows_cache()


def stop(repo: Path, untracked: Path) -> tuple[str, str]:
    guard = BranchSubagentStopGuardHandler()
    guard._branches = BranchesConfig()
    guard._project_root_override = repo
    guard._untracked_override = untracked
    event = {
        "hook_event_name": "SubagentStop",
        "session_id": SESSION,
        "agent_id": AGENT,
        "cwd": str(repo),
    }
    assert guard.matches(event)
    result = guard.handle(event)
    reason = (result.reason or "").splitlines()
    return result.decision.value, " | ".join([*reason[:3], *result.context][:6])


def show(label: str, verdict: tuple[str, str]) -> None:
    print(f"[{label}] decision={verdict[0]}\n    {verdict[1][:600]}")


# State 1: merged and removed.
repo, untracked = fresh("s1")
agent_branch(repo)
git(repo, "merge", "-q", "--no-ff", "-m", "merge", "agent-work")
git(repo, "push", "-q", "origin", "main")
git(repo, "branch", "-q", "-d", "agent-work")
show("state 1 merged+removed", stop(repo, untracked))

# State 2: pushed, open PR at the local tip, recorded by the runner's record step.
repo, untracked = fresh("s2")
agent_branch(repo)
git(repo, "push", "-q", "-u", "origin", "agent-work")
tip = git(repo, "rev-parse", "agent-work")
gh_says([{"number": 41, "headRefName": "agent-work", "baseRefName": "main",
          "headRefOid": tip, "isCrossRepository": False}])
record_open_prs_for(repo, untracked)
print("record:", (untracked / "branch-open-prs.json").read_text())
show("state 2 handed to PR #41", stop(repo, untracked))

# State 2 negative: a later local commit past the PR head.
git(repo, "switch", "-q", "agent-work")
(repo / "later.txt").write_text("y\n")
git(repo, "add", ".")
git(repo, "commit", "-q", "-m", "later")
git(repo, "switch", "-q", "main")
show("state 2 negative: commit after the PR head", stop(repo, untracked))

# State 3 / fourth-outcome: unrecorded, unpushed agent branch, no PR.
repo, untracked = fresh("s3")
agent_branch(repo)
gh_says([])
record_open_prs_for(repo, untracked)
show("unpushed, no PR (filed or blocked)", stop(repo, untracked))
show("same branch, second stop", stop(repo, untracked))
print("removal-vote markers:", sorted(p.name for p in untracked.rglob("*") if p.is_file()))

# Fourth-outcome: merged but left locally and on the remote.
repo, untracked = fresh("s4")
agent_branch(repo)
git(repo, "push", "-q", "-u", "origin", "agent-work")
git(repo, "merge", "-q", "--no-ff", "-m", "merge", "agent-work")
git(repo, "push", "-q", "origin", "main")
show("merged but still present", stop(repo, untracked))

# Fourth-outcome, remote side: unmerged agent branch left only on the remote.
repo, untracked = fresh("s5")
agent_branch(repo)
git(repo, "push", "-q", "-u", "origin", "agent-work")
git(repo, "branch", "-q", "-D", "agent-work")
print("remote heads:", git(repo, "ls-remote", "--heads", "origin").replace("\n", "; "))
show("remote-only unmerged agent branch", stop(repo, untracked))

```
