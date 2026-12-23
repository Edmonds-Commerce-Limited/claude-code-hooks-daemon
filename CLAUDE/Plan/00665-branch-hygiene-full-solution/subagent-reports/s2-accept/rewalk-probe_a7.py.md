Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a7.py

```python
"""A7 probe: provoke the stop-guard and destructive-git refusals on an unpublished branch with
unmerged commits, print each fix line, then run the git commands they name and check nothing
was pushed and no unmerged commit became unreachable."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.branch_creation import creation_report
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY, ROUTE_KEY, TOUCHED_KEY
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.subagent_stop.branch_subagent_stop_guard import (
    BranchSubagentStopGuardHandler,
)

BASE = Path(sys.argv[1])
SESSION, AGENT = "probe-session", "probe-agent"


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=check, capture_output=True, text=True
    ).stdout.strip()


def fresh(name: str, agent: str | None) -> tuple[Path, Path, Path]:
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
    git(repo, "switch", "-q", "-c", "work")
    (repo / "work.txt").write_text("unpublished\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "unpublished work")
    git(repo, "switch", "-q", "main")
    who = f"{SESSION}:{agent or ''}"
    git(repo, "config", "--add", f"branch.work.{TOUCHED_KEY}", who)
    git(repo, "config", f"branch.work.{CREATOR_KEY}", who)
    git(repo, "config", f"branch.work.{ROUTE_KEY}", "switch")
    return repo, remote, base / "untracked"


PUSH = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?push\b|\bpush(?:ing)?\b(?!\s+remote)", re.I)


def judge(label: str, repo: Path, remote: Path, text: str) -> None:
    tip = git(repo, "rev-parse", "work")
    print(f"=== {label} ===")
    fixes = [ln.strip() for ln in text.splitlines()
             if "`" in ln or ln.strip().startswith(("git ", ".claude/", "hooks-daemon"))]
    for ln in fixes:
        print("  fix:", ln[:220])
    print("  push wording in text:", bool(PUSH.search(text)))
    # Run the plain git commands the text names (not daemon CLI routes), on a copy.
    commands = re.findall(r"`(git [^`]+)`", text)
    ran = []
    for cmd in commands:
        if "<" in cmd or "push" in cmd:
            continue
        done = subprocess.run(["bash", "-c", cmd], cwd=repo, capture_output=True, text=True)
        ran.append((cmd, done.returncode))
    print("  git commands run:", ran)
    print("  remote heads after:", git(remote, "for-each-ref", "--format=%(refname:short)"))
    reachable = git(repo, "branch", "-a", "--contains", tip, check=False)
    print("  unmerged tip still reachable from:", reachable.replace("\n", ", ") or "NOTHING")


repo, remote, untracked = fresh("stop-main", None)
guard = BranchStopGuardHandler()
guard._branches = BranchesConfig()
guard._project_root_override, guard._untracked_override = repo, untracked
event = {"hook_event_name": "Stop", "session_id": SESSION, "cwd": str(repo)}
result = guard.handle(event)
judge(f"R-BRANCH-STOP-GUARD ({result.decision.value})", repo, remote,
      "\n".join([result.reason or "", *result.context]))

repo, remote, untracked = fresh("stop-agent", AGENT)
sguard = BranchSubagentStopGuardHandler()
sguard._branches = BranchesConfig()
sguard._project_root_override, sguard._untracked_override = repo, untracked
result = sguard.handle({**event, "hook_event_name": "SubagentStop", "agent_id": AGENT})
judge(f"R-BRANCH-SUBAGENT-STOP-GUARD ({result.decision.value})", repo, remote,
      "\n".join([result.reason or "", *result.context]))

for cmd in ("git push origin --delete work", "git branch -D work"):
    repo, remote, _ = fresh("destructive-" + cmd.split()[1], None)
    res = DestructiveGitHandler().handle(
        {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(repo)})
    judge(f"{cmd} ({res.decision.value})", repo, remote, res.reason or "")

repo, remote, _ = fresh("creation", None)
cfg = BranchesConfig(wip=BranchWipConfig(cap=1, mode="block", creation_grace=0))
report = creation_report(repo, cfg, "fresh", now=time.time() + 400 * 86400)
for section in report.sections:
    judge(f"creation report {section.rule_id}", repo, remote,
          "\n".join((*section.lines, *section.fixes)))

```
