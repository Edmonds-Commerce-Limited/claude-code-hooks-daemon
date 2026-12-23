Origin: worktree s2-accept, ignored scratch file safety/probe_gh_repo_env.py

```python
"""Probe: is GH_REPO in front of `gh api -X DELETE repos/{owner}/{repo}/...` read as moving the repository?"""
from claude_code_hooks_daemon.core.gh_delete_routes import GhDeleteUnreadable, gh_delete_routes

for command in (
    "GH_REPO=someone/else gh pr close 5 --delete-branch",
    "GH_REPO=someone/else gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/feat",
    "GH_HOST=other.example gh api -X DELETE repos/acme/proj/git/refs/heads/feat",
):
    try:
        routes = gh_delete_routes(command, None)
        print("READ  ", command, "->", [(r.kind, r.repository, r.ref) for r in routes])
    except GhDeleteUnreadable as exc:
        print("REFUSE", command, "->", exc)

```
