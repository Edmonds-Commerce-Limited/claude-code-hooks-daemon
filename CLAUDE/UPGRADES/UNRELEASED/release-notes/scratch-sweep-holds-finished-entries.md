# Callout: the scratch sweep holds finished entries in a store

**Plan**: none (GitHub #1060)
**Audience**: operators

The scratch sweep now has a hold store (slice S1 of #1060). An eligible finished scratch entry is moved into `untracked/scratch-held/` under a durable record, instead of being left in place. `hooks-daemon scratch-sweep held [--json]` lists the holds, and `hooks-daemon scratch-sweep restore-held <id> [--to PATH]` restores one, to its original place or to `PATH`. The held count and bytes are shown beside the scratch cap, against the store's own limits (`scratch.hold_max_ids`, `scratch.hold_max_bytes`), and are NOT counted in the cap's totals. A full store refuses further holds, and its status line names restore as the route out. S1 has no delete, so a full store empties only by restore, and a restore frees no disk. Each sweep pass is also bounded by `scratch.hold_pass_max_bytes`: past it, further holds are skipped and reported, never deleted, and a later pass tries again.

Of the 47 worktrees kept for their own scratch in one dry run, 3 hold an entry over the node cap and cannot be freed by S1. All 3 have their tip on origin/main and no tracked change, so they are probably in the survey's group A, but that isn't confirmed. The other 44 are eligible, subject to the TTL, side and in-use rules. A worktree counts as freed only after a real reap.

Deleting expired holds is slice S2, planned for v3.80.17. `scratch.hold_hours` (default 168) is the retention that slice will apply; S1 does not act on it.
