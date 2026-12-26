# Callout: a finished clone goes together with its linked worktrees

**Plan**: 00672

**Audience**: everyone

`hooks-daemon scratch remove-clone <path>` now takes a clone anywhere in the project, not only in scratch (issue #1135). Outside scratch the clone must not have been written to for 6 hours. The installed daemon under `.claude`, anything in `.git` and a folder the project tracks are out of reach.

A clone with linked worktrees is no longer refused for having them. Each worktree is judged like the clone: commits, stashes and reflogs, changed, untracked and ignored files, locks, processes, and the 6 quiet hours. If one has to stay, everything stays and the reason is named. Before anything is deleted, the worktrees and the clone are renamed and judged again, and work that arrived in between puts everything back. A worktree outside the project keeps everything, and a worktree of the project itself beside the clone is left alone.

`--dry-run` prints the same verdict and deletes nothing.
