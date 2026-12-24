# Task: Purge the scratch archive store

**Type**: data-migration
**Severity**: recommended
**Applies to**: all
**Idempotent**: yes

## Why

Scratch is now deleted outright when it is due and is never archived (issue #632), so the tars an earlier sweep packed into the archive store only take disk. The verbs that restored and purged them are gone after 3.80.17, and the daemon never touches the store, so it is deleted by hand.

## How to detect if this applies to you

It applies when the project has an archive store: `untracked/scratch-archive/` exists in the main checkout. This says how much disk it takes:

```bash
# sample
du -sh untracked/scratch-archive
```

## How to handle

Take out what you still want first: `untracked/scratch-archive/index.jsonl` says which path each `<id>.tar` came from, and `tar -xf untracked/scratch-archive/<id>.tar -C <an empty folder>` unpacks one. Then delete the folder `untracked/scratch-archive/` in the main checkout. It is permanent: the archives cannot be restored afterwards.

Also run `git grep -n 'untracked/scratch/'`: it lists tracked files that name a scratch entry. Scratch is deleted when due, so move each such entry into the plan folder it belongs to and link that, or remove the reference; the `scratch-reference` docs QA check blocks new ones.

## How to confirm

`untracked/scratch-archive/` is gone, and the `git grep` above names no concrete scratch entry.

## Rollback / if this goes wrong

None: the deletion is the point. Skip the task if you want to keep a particular archive; nothing else reads the store.
