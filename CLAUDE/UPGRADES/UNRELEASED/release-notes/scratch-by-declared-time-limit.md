# Callout: scratch is removed by its declared time limit

**Plan**: 00665
**Audience**: everyone

**This supersedes the scratch instructions in every earlier release's notes.** Where an older note says to use `scratch new --ttl-hours`, `--purpose`, a keep marker or `housekeeping --run scratch-sweep-apply`, use this instead: make each entry with `hooks-daemon scratch new <name> --ttl <limit>` and write inside the path it prints.

- **Four limits, no keep.** `<limit>` is one of 1m, 5m, 60m, 24h. The entry is `untracked/scratch/ttl-<limit>/<unix time>-<name>`, and the sweep removes it once its limit has passed since the time in its name. Nothing is kept forever: file anything worth keeping where git carries it.
- **Everything already in scratch is migrated once.** On the first start after the upgrade, every existing entry is moved into `ttl-24h/`, stamped with the migration time, and removed 24 hours later. A live session's own directory and anything holding a `.git` are left where they are.
- **One scratch per repository.** A linked worktree's entries go in the main tree's scratch. `scratch new` puts them there from any checkout.
- **A stray entry is refused by default.** A write that makes a new scratch entry outside the four folders, or without a valid stamp, is denied under R-SCRATCH-UNOWNED-ENTRY. `scratch.sweep.unowned_entry` now defaults to `block`. To get the old advisory back, set `scratch.sweep.unowned_entry: advise`.
- **`--purpose` and `--plan` are no longer recorded.** They are still accepted for one release, with a warning, and will be refused in the next.
