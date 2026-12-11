# Plan 00657: scratch and worktree size gate

**Status**: In Progress
**Created**: 2026-12-11
**Owner**: dev
**Priority**: High
**Recommended Executor**: Sonnet
**Execution Strategy**: Single Session
**GitHub Issue**: #632

## Overview

Issue #632: `housekeeping --run scratch-sweep-apply` hung for an hour on one 1.5 GB, 77,000-file session directory while holding the archive-store lock, and `worktree-reap` / `branch-sweep` refused merged worktrees over untracked leftovers. The owner's rulings (2026-12-11) changed the design: scratch can be lost and worktrees must be removable, so scratch is deleted outright when due and is never archived.

## Goals

- The scratch apply step deletes every due entry (no tar, no claim, no store lock) with a progress line and an event line per entry and a summary.
- A proven-merged worktree's untracked leftovers are deleted with it (one event line per worktree) in `worktree-reap` and `branch-sweep --clean --apply`.
- A `scratch-reference` docs QA check stops tracked markdown naming a concrete scratch entry; `scratch-sweep references` lists existing ones.
- `scratch-sweep purge-archives` empties the old archive store.

## Non-Goals

- Removing the archive store and restore code (it drains through retention; the purge command clears it).
- Removing the human-confirmed `scratch-sweep --apply` archiving route and the reviewed route: still archiving (see the journal for what remains).

## Tasks

### Phase 1: Deletion

- [x] ✅ **Task 1.1**: bounded delete primitive and `run_scratch_deletion`, wired into the housekeeping apply step.
- [x] ✅ **Task 1.2**: merged-worktree leftover disposal in worktree-reap and branch-sweep.
- [x] ✅ **Task 1.3**: `purge-archives` and `references` commands.
- [x] ✅ **Task 1.4**: `scratch-reference` docs QA check (edit, staged, sweep).
- [ ] ⬜ **Task 1.5**: remove the archiving verbs (`scratch-sweep --apply`, request, reviewed apply) and the pack/claim paths for scratch.

## Success Criteria

- [ ] Task 1.5 done and the old archive tests retired.
- [ ] Holding area: the release notes callout 005 and post-upgrade task 01 are in CLAUDE/UPGRADES/UNRELEASED/ for the release to fold in.

## Delivery & Milestones

- Delivered in the PR that addresses #632.
