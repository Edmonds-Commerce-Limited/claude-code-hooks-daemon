# Task: Empty the folders the old scratch machinery left behind

**Type**: data-migration
**Severity**: optional
**Applies to**: all projects that ran an earlier version
**Idempotent**: yes

## Why

Three folders of the main checkout are no longer written or cleaned by anything: `untracked/scratch-archive/` (tars of old entries), `untracked/scratch-held/` (entries the old sweep set aside) and `untracked/captures/` (output that `echd-capture` saved; it now writes into `untracked/scratch/ttl-60m/`). The verbs that restored from the first two are gone, and the new sweep never touches any of the three (Plan 00665).

## How to detect if this applies to you

```bash
# sample
du -sh untracked/scratch-archive untracked/scratch-held untracked/captures
```

A folder that does not exist needs nothing.

## How to handle

Look at what each folder holds before you delete it, and ask the project's owner when it holds something you did not make and cannot place.

- `untracked/scratch-archive/index.jsonl` says which path each `<id>.tar` came from. Unpack one with `tar -xf untracked/scratch-archive/<id>.tar -C <an empty folder>`.
- `untracked/scratch-held/<id>/content` is the entry itself, and `record.json` beside it says where it came from. Move `content` where you want it.
- `untracked/captures/` holds only command output.

Then delete the folders.

## How to confirm

None of the three folders exists.

## Rollback / if this goes wrong

None: the deletion is final. Leave a folder in place if you are not sure; it costs only disk.
