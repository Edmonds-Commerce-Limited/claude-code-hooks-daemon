# Callout: a finished background command no longer pins a merged worktree's quiet scratch

**Plan**: 00474
**Audience**: operators

- **What was wrong.** After a branch merged, `branch-sweep --clean --apply` and `worktree-reap --reap` kept its worktree with `evacuation refused: <file>: LIVE (a tracked background command names the entry)`. The record was a finished background command that once wrote that scratch file. A record whose process has exited is held for `scratch.background_record_max_age_hours` (24) because an exited wrapper's child may still run, so every merge held its branch for up to a day and the merged branch pool filled.
- **What changed.** For the evacuation of a MERGED worktree only, a record whose recorded pid has exited (or whose start time no longer matches) stops holding an entry once the entry has been unchanged for `branches.evacuation_quiet_minutes` (60 by default). The scratch is archived as before and stays restorable, and the run prints a `RELEASED <worktree>: <entry>: ...` line naming why it was released.
- **What still holds.** A record with no pid (it cannot be judged), a pid that is still running or cannot be read, any process whose working directory, command line, environment, open files or memory maps name the entry, and an entry changed inside the quiet window. Plain `scratch-sweep --apply` is unchanged: it still holds every such record for the full 24 hours.
- **Cost.** A child that no scan can see (for example one forked from a long-lived shell, with a command line that does not name the entry, sleeping for longer than the quiet window before it writes) is not protected. Its file is in the archive and `scratch-sweep restore` brings it back.
