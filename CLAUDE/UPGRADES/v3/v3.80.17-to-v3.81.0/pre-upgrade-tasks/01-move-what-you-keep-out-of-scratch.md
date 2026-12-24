# Task: Move anything worth keeping out of scratch, and stop calling the removed scratch verbs

**Type**: workflow-change
**Severity**: recommended
**Applies to**: all projects that keep anything under `untracked/scratch/`, or whose scripts call a scratch verb
**Idempotent**: yes
**Detect**: `untracked/scratch/[A-Za-z0-9_]{3,}|\.scratch-keep|scratch-sweep|scratch retire|scratch-inventory-refresh|housekeeping --run|--ttl-hours`
**Detect in**: `*.sh`, `*.py`, `Makefile`, `.github/workflows/*`, `docs/*`, `CLAUDE/Plan/[0-9]*`

## Why

From v3.81.0 a scratch entry lives for the time limit its author declared, and nothing keeps it past that (Plan 00665). Everything already in scratch goes about 48 hours after the upgrade: a 24-hour migration date, then 24 hours in the 24-hour folder. A `.scratch-keep` file holds nothing any more, and neither does a tracked file that names the entry. There is no archive to restore from.

One thing waits: from v3.81.1, what lies in the `untracked/scratch` of a worktree locked with `git worktree lock` stays there until the worktree is unlocked, and then goes the same way. In v3.81.0 a lock does not hold it (#1145).

The verbs `scratch-sweep`, `scratch-inventory-refresh`, `scratch retire` and `housekeeping --run` are gone, so a script that calls one fails.

## How to detect if this applies to you

The gate has listed the lines that name a scratch entry, a keep marker or a removed verb, in the kinds of file that `Detect in` names. It does not read other files, and it cannot see scratch itself, because scratch is not in git. Look there too, in the main checkout and in every linked worktree:

```bash
# sample
find untracked/scratch -name .scratch-keep
git grep -n 'untracked/scratch/'
```

## How to handle

1. For each kept or named entry, decide whether it is worth keeping. If it is, commit it where git carries it (for example the plan folder that names it) or move it out of scratch, and point the document at the new place. Do this BEFORE you go on with the upgrade.
2. In scripts, replace a hand-made scratch path with the path that `hooks-daemon scratch new <name> --ttl <1m|5m|60m|24h>` prints. The verb exists from v3.81.0.
3. Delete calls to the removed verbs. Expired entries are removed without a command.

Ask the project's owner before you delete anything you did not make. Leaving it in scratch is a decision to delete it.

## How to confirm

The `find` above names nothing you still want, and every document that named a scratch entry names a tracked file instead.

## Rollback / if this goes wrong

An entry the sweep removed cannot be restored. Until the migration date, everything is still where it was.
