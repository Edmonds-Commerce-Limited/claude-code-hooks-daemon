# Plan 00657: scratch and worktree size gate

**Status**: Complete (2026-12-11)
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

- Removing the archive store read side (restore, keep, status): it stays so an existing archive can be read until `purge-archives` clears it.

## Tasks

### Phase 1: Deletion

- [x] ✅ **Task 1.1**: bounded delete primitive and `run_scratch_deletion`, wired into the housekeeping apply step.
- [x] ✅ **Task 1.2**: merged-worktree leftover disposal in worktree-reap and branch-sweep.
- [x] ✅ **Task 1.3**: `purge-archives` and `references` commands.
- [x] ✅ **Task 1.4**: `scratch-reference` docs QA check (edit, staged, sweep).
- [x] ✅ **Task 1.5**: remove the archiving verbs (`scratch-sweep --apply`, request, reviewed apply) and the pack/claim paths for scratch.
- [x] ✅ **Task 1.6**: remove the archive-first evacuation route (`worktree_evacuate`, `worktree_scratch_evacuation`, `scratch_first`, `scratch_only`) and the apply, adopt, claim-write, resume and expiry-sweep code only they used; an end-to-end test covers `worktree-reap --reap` and `branch-sweep --clean --apply` disposing a merged worktree.
- [x] ✅ **Task 1.7**: post-upgrade task 02, landing the upgrade commit in a repo over the branch WIP cap (exemption tracked as #645).
- [x] ✅ **Task 1.8**: `worktree-reap` accepts Plan 00656's holder proof (a tip held by a live-verified remote ref, `live_holder_proof`) as landed, alongside ancestry; a stale or gone holder refuses.

## Success Criteria

- [x] Task 1.5 done and the old archive tests retired.
- [x] Holding area: the release notes callout 005 and post-upgrade task 01 are in CLAUDE/UPGRADES/UNRELEASED/ for the release to fold in.

## Delivery & Milestones

- Delivered in PR 642 (merge `caeba9e0a`) and PR 647 (merge `ad433acb4`); the holding area carries release note 005 and post-upgrade tasks 01 and 02 for v3.80.0.
