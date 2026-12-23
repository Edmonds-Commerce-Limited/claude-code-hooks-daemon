# Callout: scratch is removed by its declared time limit

**Plan**: 00665
**Audience**: everyone

**This supersedes the scratch instructions in every earlier release's notes.** Where an older note says to use `scratch new --ttl-hours`, `--purpose`, a keep marker or `housekeeping --run scratch-sweep-apply`, use this instead: make each entry with `hooks-daemon scratch new <name> --ttl <limit>` and write inside the path it prints.

- **Four limits, no keep.** `<limit>` is one of 1m, 5m, 60m, 24h. The entry is `untracked/scratch/ttl-<limit>/<unix time>-<name>`, and the sweep removes it once its limit has passed since the time in its name. Nothing is kept forever: file anything worth keeping where git carries it.
- **Everything already in scratch is migrated once, on an announced date.** The first time the upgraded daemon sees a checkout, it records a migration date 24 hours after that moment in `untracked/scratch-migration.json`. Every SessionStart and prompt line names the date until then. From that date, every existing entry is moved into `ttl-24h/`, stamped with the migration time, and removed 24 hours later. An entry is left where it is, and named, when it holds a `.git`, when a process has its working directory inside it, or when it is the old session directory of any session seen in the last 24 hours. That directory moves once its session has gone quiet.
- **`scratch.sweep.auto_apply` is gone.** The sweep only removes what is past the limit its author declared, so there is nothing left to turn off. A config that still sets it loads, logs one warning per daemon start, and ignores it: delete the key.
- **One scratch per repository.** A linked worktree's entries go in the main tree's scratch. `scratch new` puts them there from any checkout.
- **A stray entry is refused by default.** A write that makes a new scratch entry outside the four folders, or without a valid stamp, is denied under R-SCRATCH-UNOWNED-ENTRY. `scratch.sweep.unowned_entry` now defaults to `block`. To get the old advisory back, set `scratch.sweep.unowned_entry: advise`.
- **Done worktrees are cleaned with one explicit verb.** Run `bin/hooks-daemon worktree-reap --reap --whole`: a worktree whose work has landed has its `untracked/scratch` entries moved into `ttl-24h`, and is then removed whole. The prompt-time hygiene line names this verb whenever it sees any done worktree; it never removes one itself.
- **`--purpose` and `--plan` are no longer recorded.** They are still accepted for one release, with a warning, and will be refused in the next.
