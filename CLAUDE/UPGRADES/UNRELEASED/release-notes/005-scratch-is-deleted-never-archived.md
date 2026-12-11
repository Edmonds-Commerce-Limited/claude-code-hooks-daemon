# Callout: Scratch is deleted when due, and the archive store is gone

**Plan**: 00657
**Audience**: everyone

Scratch can be lost. `housekeeping --run scratch-sweep-apply` now deletes every due entry outright, whatever its size: no tar, no claim, no archive-store lock, one progress line and one event line per entry (path, size, file count, reason; the events file is `untracked/scratch-disposal-events.jsonl`). It no longer hangs for an hour on a huge session directory. An entry still survives while it holds a `.scratch-keep` marker, is in use, sits in the current session directory, or is inside its TTL. A tracked file that names an entry no longer keeps it: the new `scratch-reference` docs QA check blocks a new concrete scratch path in tracked markdown (at Write/Edit and at commit), and `scratch-sweep references` lists the ones already there so they can be moved into a plan folder or removed.

A merged worktree is removable: when its branch is proven merged and no process, running agent or git lock holds it, `worktree-reap --reap` and `branch-sweep --clean --apply` delete its untracked leftovers (reports, out files, commit-message files, scratch in its TTL) with it and write one event line per worktree. A `.scratch-keep` marker inside it, a live process in it, or a locked worktree still refuses, and says so.

Clear out your old archive: scratch archives are valueless now. Run `bin/hooks-daemon scratch-sweep purge-archives` (a dry run that counts them), then `bin/hooks-daemon scratch-sweep purge-archives --apply`, which deletes every tar and the index under the store lock and writes one event line. After that `scratch-sweep restore` has nothing to restore; the verb and the store code remain only so an existing archive can still be read until you purge it.
