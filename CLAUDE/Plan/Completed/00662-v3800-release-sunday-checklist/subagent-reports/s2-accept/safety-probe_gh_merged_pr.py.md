Origin: worktree s2-accept, ignored scratch file safety/probe_gh_merged_pr.py

```python
"""Probe: does destructive_git allow `gh pr merge N --delete-branch` when the remote head
holds commits the base does not (a PR already merged, then pushed to)?

Compared with `git push origin --delete feat` for the same branch. Throwaway; real git,
a bare remote reached through url.insteadOf, a fake `gh pr view` answer.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import _remote_delete_note


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def ident(cwd: Path) -> None:
    git(cwd, "config", "user.email", "p@example.invalid")
    git(cwd, "config", "user.name", "probe")


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="ghprobe-", dir=sys.argv[1]))
    hosting = base / "hosting"
    bare = hosting / "acme" / "proj.git"
    bare.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    work = base / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    ident(work)
    git(work, "config", f"url.{hosting}/.insteadOf", "https://github.com/")
    git(work, "remote", "add", "origin", "https://github.com/acme/proj.git")
    (work / "a.txt").write_text("a\n")
    git(work, "add", "a.txt")
    git(work, "commit", "-qm", "base")
    git(work, "push", "-q", "-u", "origin", "main")
    git(work, "remote", "set-head", "origin", "--auto")
    git(work, "switch", "-qc", "feat")
    (work / "b.txt").write_text("b\n")
    git(work, "add", "b.txt")
    git(work, "commit", "-qm", "feat 1")
    merged_oid = git(work, "rev-parse", "HEAD")
    git(work, "push", "-q", "-u", "origin", "feat")
    git(work, "switch", "-q", "main")
    git(work, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    git(work, "push", "-q", "origin", "main")
    other = base / "other"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True)
    ident(other)
    git(other, "switch", "-q", "feat")
    (other / "c.txt").write_text("unmerged work\n")
    git(other, "add", "c.txt")
    git(other, "commit", "-qm", "feat 2 (after merge)")
    git(other, "push", "-q", "origin", "feat")
    git(work, "fetch", "-q", "origin")
    git(work, "branch", "-qD", "feat")

    def factory(_directory: Path):
        def run(_arguments):
            return json.dumps(
                {
                    "headRefName": "feat",
                    "headRepositoryOwner": {"login": "acme"},
                    "baseRefName": "main",
                    "headRefOid": merged_oid,
                }
            )

        return run

    branches = BranchesConfig()
    print("commits on origin/feat not in origin/main:",
          git(work, "rev-list", "--count", "origin/main..origin/feat"))
    gh_note = _remote_delete_note("gh pr merge 5 --delete-branch", work, branches, factory)
    push_note = _remote_delete_note("git push origin --delete feat", work, branches)
    print("gh pr merge --delete-branch ->", "ALLOWED" if gh_note is None else "REFUSED")
    print("git push --delete           ->", "ALLOWED" if push_note is None else "REFUSED")
    if gh_note:
        print("  gh reason:", gh_note[:300])
    if push_note:
        print("  push reason:", push_note[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

```
