# Callout: the worktree prune also protects every commit any of a gone worktree's reflogs names

**Plan**: 00665
**Audience**: operators

The hygiene run's prune of worktree registrations whose folder is gone now also protects a commit that a reflog names only as the id an entry moved from (the oldest surviving entry of a reflog whose earlier entries expired or were deleted), and the reflogs of the per-worktree refs (`refs/worktree/`, `refs/bisect/`, `refs/rewritten/`), not only their current tips. Git lists the reflogs, prints the ids each entry moved to, and resolves the id the oldest entry moved from; on the files ref backend every entry's two ids are also read from the reflog file. A registration holding such a commit that no other ref reaches, one with more reflogs than are read, or one whose reflog cannot be read, is left in place and named in the log, as before. A git too old to list reflogs (before 2.44) falls back to HEAD and the per-worktree refs that exist.
