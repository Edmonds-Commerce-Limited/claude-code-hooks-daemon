# Task: Have a person delete the retired scratch keys from the config

**Type**: config-migration
**Severity**: recommended
**Applies to**: all projects whose config sets one of the retired keys
**Idempotent**: yes
**Detect**: `^\s*(auto_apply|max_listed|caps|archive|filing|max_ttl_hours|max_lifetime_hours|min_age_minutes|hold_max_bytes|hold_max_ids|hold_pass_max_bytes|background_record_max_age_hours|finished_quiet_seconds|scratch_cap_guard|scratch_keep_marker_guard|scratch_inventory_refresher)\s*:`
**Detect in**: `.claude/hooks-daemon.yaml`, `.claude/hooks-daemon.yml`

## Why

Scratch is now removed by the time limit its author declared, so the keys that tuned the old sweep do nothing (Plan 00665). A config that still sets one loads, and the daemon logs one warning per key at each start. A setting that looks as if it holds something back, such as `scratch.sweep.auto_apply: false`, holds nothing back.

## How to detect if this applies to you

The lines listed for this task set a key with a retired name. It is retired only under `scratch:` or `scratch.sweep:`, or as one of the three handler names under `handlers:`. The same word anywhere else in the config is not affected. `scratch.keep` is retired too.

## How to handle

Ask the project's owner to delete the keys, or to say that you may. The guard configuration is a person's to change. If the whole `scratch:` section holds only retired keys, delete the section.

`scratch.sweep.unowned_entry` is not retired. Its default is now `block`; set it to `advise` to keep the old advisory.

## How to confirm

Restart the daemon and read its log: no line says that a `scratch` key is gone, obsolete or ignored.

## Rollback / if this goes wrong

Nothing reads these keys, so putting them back changes nothing except the warning.
