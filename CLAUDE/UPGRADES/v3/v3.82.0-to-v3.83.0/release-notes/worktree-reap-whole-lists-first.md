# Callout: `worktree-reap --whole` lists what it would remove

**Plan**: 00665
**Audience**: everyone

**`hooks-daemon worktree-reap --whole` without `--reap` is now the dry run of `--reap --whole`** (issue #1140). It used to answer with an error. It fetches the remote, judges every worktree with the same checks, and prints one line for each:

- `WOULD REAP`: the worktree is done. The line says how many scratch entries would move, how many ignored files would go, and which commits only its reflog holds would be pinned.
- `KEEP`: the same line, with the same reason, the reap would print.

No worktree, branch, scratch entry or pin is changed. The exit code is the one the reap would give: 1 when a worktree is kept. `--only <name or path>` works as before.

`branch-sweep --clean` without `--apply` lists branches only. It now says so, and names the command above for the worktrees.
