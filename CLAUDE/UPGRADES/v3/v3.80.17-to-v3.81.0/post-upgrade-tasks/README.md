# Post-Upgrade Tasks — v3.80.17 → v3.81.0

> Convention and schema live in `CLAUDE/UPGRADES/UNRELEASED/post-upgrade-tasks/README.md`. This file is the **per-release index**.

## About this directory

Task files here are **instructions to follow after upgrading** to this version. They are advisory only: nothing runs them automatically.

## Task index

<!-- BEGIN TASK INDEX -->

| File | Type | Severity | Applies to | One-line summary |
| --- | --- | --- | --- | --- |
| `01-delete-the-retired-scratch-keys.md` | config-migration | recommended | projects whose config sets a retired key | A person deletes the retired `scratch` keys and handler names |
| `02-empty-the-old-scratch-stores.md` | data-migration | optional | projects that ran an earlier version | Look through and delete the old archive, hold and capture folders |

<!-- END TASK INDEX -->
