# Plan 00654 live run, 12 December 2026

Evidence for success criterion 190, run after the pre-release batch landed (main at `bb211cc38`, which holds this
plan's merge `c680f882f` and Plan 00661's worktree seeding).

## Setup

- `scripts/dummy-client-repo.sh create --bare-remote`: a real client install built by the production installer,
  its daemon under `HOSTNAME=dummy-client-repo`, its daemon directory a clone of a local bare repository.
- The fixture project's only remote is a local bare repository (`untracked/dummy-client-project-remote.git`); the
  installer's placeholder `https://example.invalid/dummy-client.git` was replaced. No GitHub remote at any point.
- `branches.mode: single-branch` in the fixture's `.claude/hooks-daemon.yaml`; `config-validate` valid, daemon
  RUNNING after restart (`02-restart-validate-status.txt`).

## What ran

1. A nested headless `claude -p` in the fixture, prompted to dispatch an `isolation: worktree` sub-agent
   (`prompt.txt`). It exited with `authentication_failed` / "Not logged in" after SessionStart, with no model turn
   (`03-nested-session-excerpt.md`; the raw capture is not filed because it carries real session UUIDs). A child `claude` in this container cannot reach the session's credentials.
2. The same sequence, driven by feeding real hook payloads to the installed client hooks and running the git steps:
   - `.claude/hooks/worktree-create` made `.claude/worktrees/agent-live00654-2290bad6` on branch
     `agent-live00654-2290bad6`, seeded from origin/main `0ad5d09` (`10-worktree-create.*`).
   - A commit in that worktree: `48fbb6216` (`live-run.txt`).
   - `git merge --ff-only` was denied by the fixture daemon: `R-GIT-MERGE-FF-DEFAULT`, fix "Use git merge --no-ff".
     `git merge --no-ff` and `git push origin main` were allowed with no cite (`11-pretooluse-probes.txt`,
     `probe-pretooluse.sh`).
   - Merge commit `10cd06f` (parents `0ad5d09` and `48fbb62`) is on main and on the bare remote.
   - `.claude/hooks/worktree-remove` removed the worktree and deleted the branch; daemon log: "worktree_remove:
     agent-live00654-2290bad6 (made by WorktreeCreate): Deleted branch(es): agent-live00654-2290bad6"
     (`12-worktree-remove.*`, `31-fixture-daemon-logs-filtered.txt`).
   - Afterwards `refs/heads` holds only main and `git worktree list` only the main checkout; both graphs and
     `git remote -v` are in `20-final-git-state.txt`.

## Verdict

The hook path and every landing guard ran live in a real client install. The one step not exercised is Claude Code
itself emitting WorktreeCreate and WorktreeRemove around a model's Agent call. The coordinator ruled (12 December
2026\) that criterion 190 is met on this evidence, with that limit stated.

## Side findings

Ledgered in Plan 00474: N963 (`gh` run against a non-GitHub remote, with a WARNING traceback) and N964 (should the
stop guard count a regenerated CLAUDE.md block as dirty in single-branch mode?).
