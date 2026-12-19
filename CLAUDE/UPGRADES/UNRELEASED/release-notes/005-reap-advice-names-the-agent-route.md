# Callout: worktree-reap names the agent route and judges a removal's loss by the guard's rule

**Plan**: none (GitHub #862)
**Audience**: operators

No worktree or branch removal advice says a human must decide, approve or sign off any more. The KEEP refusal of `worktree-reap` now gives one agent route: inspect the listed paths, land anything worth keeping (commit on the branch, push, merge), remove leftovers that are only agent logs, caches or generated output with `rm` in a separate command (at most 150 paths per `rm`), then run a plain `git worktree remove <path>`. A worktree kept for unproven commits, a live process, an unreadable remote or its age gets its own agent action. The `destructive_git` text for R-GIT-WORKTREE-REMOVE-FORCE and the worktree summary line no longer end with "ask a human". A guard test fails the build if any such advice reintroduces human sign-off wording.

`worktree-reap` also decides what a removal would lose with the same rule the git guard uses, the configured `branches.cleanup_after_merge.regenerable` globs. Before, a merged worktree holding only content those globs name (the Python command cache, venv bootstrap logs, a venv directory, `__pycache__`, `*.egg-info`) was kept by the reap while the guard allowed a plain `git worktree remove` of it. Now it is reaped, and an ignored file no glob names still keeps the worktree and is named in the line.

The standing authorisation for expired-scratch cleanup no longer tells a seat never to use `rm` on scratch. A seat removes its own scratch itself, in the same command that consumed it, at most 150 paths per `rm`; the sweep stays the route for expired entries in general.
