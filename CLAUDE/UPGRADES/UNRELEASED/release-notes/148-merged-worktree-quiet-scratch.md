# Callout: a freshly merged worktree is no longer held for a day by its own scratch

**Plan**: 00646
**Audience**: client projects

- **What changed.** `branch-sweep --clean --apply` and `worktree-reap --reap` used to keep a merged worktree while any entry in its `untracked/scratch/` was inside its 24-hour TTL, or named by a tracked file. Every merge held its branch for a day, the merged pool filled and branch creation was refused. An entry held by its age alone is now archived once nothing in it has changed for `branches.evacuation_quiet_minutes` (new, default `60`, minimum `0`), and the worktree is removed.
- **Restorable.** The entry goes into the main checkout's store like any other, with its restore line printed, held under the long UNCERTAIN retention (never the short one). An entry a tracked file names, old or young, is archived as REFERENCED with no expiry date, so it is kept for ever and restores like any archive; it no longer holds the worktree.
- **Still holds.** An entry something is using (a process working in it, a file held open, a recorded background command), a kept, protected or stuck entry, an incomplete classification, and an entry written inside the quiet window (named in the refusal). The check runs again just before packing.
- **Not changed.** Plain `scratch-sweep --apply` in the main checkout still honours the TTL.
