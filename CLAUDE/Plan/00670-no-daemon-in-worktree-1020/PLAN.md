# Plan 00670: no daemon in a worktree (#1020, #1006)

**Status**: In Progress
**Created**: 2026-12-21
**Owner**: dev
**Priority**: High
**GitHub Issue**: #1020, #1006
**Recommended Executor**: Opus
**Execution Strategy**: Single-threaded

## Overview

Owner rule Q44: a git worktree never has the hooks daemon installed or running, and
cloning the daemon into a worktree is blocked. A linked worktree of the daemon's own
repository matched the raw self-install clone markers, so `init.sh` rooted a daemon
there. `start_daemon` ran, `_venv_self_heal` built a venv keyed to the worktree, and
the daemon's runtime files then held the worktree in `worktree-reap` (#1006). The
release procedure started one deliberately: RELEASING.md Step 12.0 ran
`./bin/hooks-daemon restart` in the release worktree.

Part (a) refuses the daemon in a worktree:

- `ensure_daemon` asks `_hooks_daemon_in_worktree` before every other step. A linked
  worktree, or a raw daemon clone inside one, gets the existing "Not active in this
  linked git worktree" advice, with no start, no build and no daemon contact.
- `bin/hooks-daemon` refuses every verb there, and now carries the shared
  linked-worktree guard block.
- Step 12.0 runs in a scratch clone inside the main checkout (coordinator ruling B).

Part (b), the removal gate treating daemon runtime files in a worktree as regenerable,
waits on a coordinator ruling. It reverses the pinned O10 test class
`TestSelfInstallRuntimeStoresAreNotLetThrough`.

## Goals

- No hook and no CLI verb builds a venv or starts a daemon in a linked worktree, or in a
  clone placed inside one.
- The main checkout, and a clone inside it (the release gate's), are unaffected.

## Non-Goals

- #1027 (regenerable tracked changes), a v3.80.15 item.

## Tasks

### Phase 1: Refuse the daemon in a worktree (part a)

- [x] ✅ **Task 1.1**: RED tests in
  `tests/integration/test_worktree_never_runs_daemon_1020.py` (stub venv driver records
  every call).
- [x] ✅ **Task 1.2**: `init.sh` `_hooks_daemon_in_worktree` gate in `ensure_daemon`.
- [x] ✅ **Task 1.3**: `bin/hooks-daemon` refusal; wrapper added to the guard block's
  carriers.
- [x] ✅ **Task 1.4**: RELEASING.md Step 12.0 scratch-clone route.
- [ ] ⬜ **Task 1.5**: Independent read-only review by seat .2 (Opus-class), with notes in
  this plan's journal.

### Phase 2: Runtime files are regenerable (part b, #1006)

- [ ] ⬜ **Task 2.1**: Coordinator ruling on the O10 test class, then TDD.

## Success Criteria

- [ ] Targeted tests pass; batch CI is green on the release branch.
- [ ] The fix ships in v3.80.14, and its entry sits in the pending-release holding area
  until then.
- [ ] After it lands, the two old release worktrees are reaped.

## Delivery & Milestones

- Part (a): 98e32041b (init.sh gate) and the wrapper/doc commit on
  `fix/1020-no-daemon-in-worktree`.
