# Pre-Upgrade Tasks — v3.80.17 → v3.81.0

> Convention and schema live in `CLAUDE/UPGRADES/UNRELEASED/pre-upgrade-tasks/README.md`. This file is the **per-release index**.

## About this directory

Task files here describe changes a project must hear about **before** this version is deployed into it. The upgrade gate runs each task's `**Detect**` pattern over the project, names every hit at `file:line`, and stops the upgrade until the upgrading agent acknowledges it.

## Task index

<!-- BEGIN TASK INDEX -->

| File | Type | Severity | Applies to | One-line summary |
| --- | --- | --- | --- | --- |
| `01-move-what-you-keep-out-of-scratch.md` | workflow-change | recommended | projects that keep anything in scratch, or call a scratch verb | Move anything worth keeping out of scratch before upgrading; the old scratch verbs are gone |
| `02-save-ignored-files-of-done-worktrees.md` | workflow-change | recommended | projects that work in linked worktrees | A finished worktree is now removed with its git-ignored files |

<!-- END TASK INDEX -->
