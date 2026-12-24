# Task: Copy what you need out of the ignored files of finished worktrees

**Type**: workflow-change
**Severity**: recommended
**Applies to**: all projects that work in linked git worktrees
**Idempotent**: yes
**Detect**: `^[^#]*(git worktree (add|remove)|worktree-reap)`
**Detect in**: `*.sh`, `*.py`, `Makefile`, `.github/workflows/*`

## Why

From v3.81.0 the automatic branch cleanup removes a worktree whose work has landed even when it still holds git-ignored files, and those files are deleted with it (Plan 00665). Before, an ignored file that was not a cache, build output or expired scratch kept the whole worktree. Only the worktree's `untracked/scratch` entries are moved out, into the main checkout's 24-hour folder.

A plain `git worktree remove` is also refused more often: when only the worktree's own reflog holds a commit, for example the one an amend or a rebase replaced (GitHub #1118).

## How to detect if this applies to you

The gate has listed scripts that make or remove worktrees. The files themselves are ignored by git, so look for them in each worktree that `git worktree list` names:

```bash
# sample, run inside a worktree
git status --short --ignored
```

## How to handle

Copy out any ignored file you still need: a local settings file, a report nobody committed, captured output. Caches and build output can go. A worktree is kept while it has uncommitted or untracked files, while a process or an agent uses it, while it is locked, and for 60 minutes after anything in it was written.

Where a script removes a worktree and is now refused, let it run `hooks-daemon worktree-reap --reap --whole --only <name>`, which keeps such commits for 14 days under `refs/reaped/`.

## How to confirm

No finished worktree holds an ignored file you would miss.

## Rollback / if this goes wrong

A deleted ignored file cannot be restored. A pinned commit can: `git log refs/reaped/<name>/<n>`.
