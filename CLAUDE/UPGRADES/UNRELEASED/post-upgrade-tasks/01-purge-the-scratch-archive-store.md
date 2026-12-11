# Task: Purge the scratch archive store

**Type**: data-migration
**Severity**: recommended
**Applies to**: all
**Idempotent**: yes

## Why

Scratch is now deleted outright when it is due and is never archived (issue #632), so the tars an earlier sweep packed into the archive store are valueless and only take disk. Restoring from them goes away with them.

## How to detect if this applies to you

It applies when the project has an archive store: `untracked/scratch-archive/` exists in the main checkout. A dry run says how many archives and how many bytes:

```bash
# sample
bin/hooks-daemon scratch-sweep purge-archives
```

## How to handle

Run the dry run, read the count, then delete: `bin/hooks-daemon scratch-sweep purge-archives --apply`. It takes the store lock, deletes every archive and the index and events files, and appends one event line (count and bytes) to `untracked/scratch-disposal-events.jsonl`. It is permanent: the archives cannot be restored afterwards. Run it from the main checkout, not a linked worktree.

Also run `bin/hooks-daemon scratch-sweep references`: it lists tracked files that name a concrete scratch entry. Scratch is deleted when due, so move each such file into the plan folder it belongs to and link that, or remove the reference; the `scratch-reference` docs QA check blocks new ones.

## How to confirm

`purge-archives` (dry run) reports 0 archives, and `scratch-sweep references` reports that no tracked file names a scratch entry.

## Rollback / if this goes wrong

None: the deletion is the point. Skip the task if you want to keep a particular archive; nothing else reads the store.
