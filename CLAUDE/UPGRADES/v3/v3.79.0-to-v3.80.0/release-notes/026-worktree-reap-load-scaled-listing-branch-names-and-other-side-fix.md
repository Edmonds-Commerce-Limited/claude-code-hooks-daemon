# Callout: `worktree-reap` waits longer under load, accepts branch names, and names other-side worktrees

**Plan**: 00665
**Audience**: everyone

The ignored-file listing that `worktree-reap` and `branch-sweep --clean` run before a removal was cut at a fixed 5 seconds, so a large worktree on a loaded host was refused. It now runs on that base scaled by host load, up to 120 seconds. A timeout still keeps the worktree; nothing is removed on a read that did not finish.

`worktree-reap --only` now accepts a worktree's branch name (the name `branch-sweep` reports) as well as its directory name.

A worktree registered at a path this side cannot see (a container path seen from the host, or the reverse) is still never removed from here. Its report line now says to run the reap inside the container if the container registered it, or on the host if the host did.
