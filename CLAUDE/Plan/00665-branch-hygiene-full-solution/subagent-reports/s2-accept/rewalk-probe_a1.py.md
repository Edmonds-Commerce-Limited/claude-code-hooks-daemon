Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a1.py

```python
"""A1 probe: real merge hook, then the real prompt handler's hygiene runner, nothing injected
except the run starter (inline instead of a thread) and the gh on PATH."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.handlers.post_tool_use.cleanup_after_merge import (
    CleanupAfterMergeHandler,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)

BASE = Path(sys.argv[1])
MODE = sys.argv[2] if len(sys.argv) > 2 else "act"
SESSION = "probe-session"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


if BASE.exists():
    shutil.rmtree(BASE)
BASE.mkdir(parents=True)
remote = BASE / "remote.git"
git(BASE, "init", "-q", "--bare", "-b", "main", str(remote))
repo = BASE / "repo"
git(BASE, "clone", "-q", str(remote), str(repo))
for k, v in (("user.email", "p@example.com"), ("user.name", "p"), ("commit.gpgsign", "false")):
    git(repo, "config", k, v)
(repo / ".git" / "info" / "exclude").write_text("untracked/\n")
git(repo, "checkout", "-q", "-b", "main")
git(repo, "commit", "-q", "--allow-empty", "-m", "root")
git(repo, "push", "-q", "-u", "origin", "main")
git(repo, "remote", "set-head", "origin", "main")

wt = BASE / "wt-unit"
git(repo, "worktree", "add", "-q", "-b", "unit", str(wt), "main")
(wt / "unit.txt").write_text("unit\n")
git(wt, "add", "unit.txt")
git(wt, "commit", "-q", "-m", "unit work")
git(wt, "push", "-q", "-u", "origin", "unit")

config = BranchesConfig.model_validate({"default": "main", "cleanup_after_merge": {"mode": MODE}})

# The seat merges and pushes, then the PostToolUse hook fires for that Bash call.
git(repo, "merge", "-q", "--no-ff", "-m", "merge unit", "unit")
git(repo, "push", "-q", "origin", "main")
merge_hook = CleanupAfterMergeHandler()
merge_hook._branches = config
event = {
    "hook_event_name": "PostToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "git merge --no-ff unit"},
    "cwd": str(repo),
    "session_id": SESSION,
}
assert merge_hook.matches(event), "merge hook did not match"
result = merge_hook.handle(event)
print("merge hook context:", result.context)
record = list((repo / "untracked").rglob("*")) if (repo / "untracked").exists() else []
print("record files:", [str(p.relative_to(repo)) for p in record if p.is_file()])
print("after hook: worktree exists =", wt.exists(),
      "| local =", bool(git(repo, "branch", "--list", "unit")),
      "| remote =", bool(git(repo, "ls-remote", "--heads", "origin", "unit")))

# The next prompt: the real UserPromptSubmit handler kicks the real runner (all default
# steps), run inline so the probe can read the result.
prompt = BranchPoolPressurePromptHandler()
prompt._branches = config
prompt._project_root_override = repo
prompt._hygiene = HygieneRunner(start=lambda job: job())
t0 = time.time()
prompt.matches({"hook_event_name": "UserPromptSubmit", "prompt": "next", "session_id": SESSION,
                "cwd": str(repo)})
print(f"runner took {time.time() - t0:.1f}s")
print("second prompt report:", prompt._due)

print("after run: worktree exists =", wt.exists(),
      "| local =", bool(git(repo, "branch", "--list", "unit")),
      "| remote =", bool(git(repo, "ls-remote", "--heads", "origin", "unit")))
print("worktree list:", git(repo, "worktree", "list", "--porcelain").count("worktree "), "entries")
print("merged refs left:", git(repo, "branch", "-a", "--merged", "main",
                               "--format=%(refname)"))
print("all refs:", git(repo, "for-each-ref", "--format=%(refname)"))
print("remote refs:", git(remote, "for-each-ref", "--format=%(refname)"))

```
