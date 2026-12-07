# Pre-Upgrade Tasks — v3.76.0 → v3.77.0

> Convention, schema and the detection contract live in `CLAUDE/UPGRADES/UNRELEASED/pre-upgrade-tasks/README.md`. This file is the **per-release index** — populate it with the tasks that ship for this specific upgrade.

## About this directory

Task files here describe changes a project must hear about **before** this version is deployed into it. The upgrade gate runs each task's `**Detect**` pattern over the project being upgraded, names every hit at `file:line`, and stops the upgrade until the upgrading agent acknowledges it. The owner must also approve when a `critical` task finds anything.

## Task index

<!-- BEGIN TASK INDEX — populate with the tasks moved in from UNRELEASED/ at release time -->

| File                                              | Type             | Severity    | Applies to                              | Detect                               | One-line summary                                                                    |
| ------------------------------------------------- | ---------------- | ----------- | --------------------------------------- | ------------------------------------ | ----------------------------------------------------------------------------------- |
| `01-remove-copy-mode-seeds-of-protected-files.md` | config-migration | recommended | projects seeding worktrees in copy mode | `^\s*(default_)?mode:\s*["']?copy\b` | A copy-mode seed of a protected file now aborts worktree creation: use symlink mode |

<!-- END TASK INDEX -->
