# Callout: branch-sweep now clears merged worktrees with an unreadable git pointer or a cited loose capture

**Plan**: 00474
**Audience**: operators

- **What was wrong.** `branch-sweep --clean --remote --apply` still kept two kinds of merged branch. One had a scratch copy holding a `.git` pointer file the sweep could not read (a test fixture built to be broken): the whole classification was called incomplete, so "which entries other entries depend on is unknown" refused every entry. The other held a loose file directly in `untracked/` (such as `untracked/qa.txt`) that a tracked file mentions by name; the claim refused it with "renamed-back (entry is live)" although nothing was running.
- **What changed.** For a merged worktree's evacuation only: an unreadable pointer no longer makes the classification incomplete. Every actionable entry stays held as not judged and is archived into a never-expiring archive, restorable with its restore line, and every real hold (a repository another entry depends on, a keep marker, a running process) still keeps the worktree. A loose `untracked/` file a tracked file cites is archived the same never-expiring way, as scratch entries already were. A plain `scratch-sweep` still reports the unreadable pointer as incomplete, and its message now says to repair or delete the pointer file, or evacuate the worktree.
- **Nothing to do.** No option. Restore with the `scratch-sweep restore` line the sweep prints.
