# Plan 00656: branch hygiene merged is handover

**Status**: In Progress
**Created**: 2026-12-11
**Owner**: dev
**Priority**: High
**Recommended Executor**: Sonnet
**Execution Strategy**: Single-Threaded

## Overview

Owner-approved spec (hooks-daemon question Q14; the owner's go-ahead, lts-ops
coordinator sign-off). Branch hygiene today is a many-state ledger with a list of
integration lines, a "handed over to running agents" state, and a pool warning
said on every tool call and prompt. This plan collapses it to one rule: a branch
whose tip git proves is inside another remote branch has been handed over, and
the daemon removes it itself and says so once.

Landings are merge-commit only (Plan 00655), so ancestry is exact: a merged
branch's tip is always an ancestor of the branch it landed in.

## Requirements

- **R1 MERGED = HANDED OVER.** A branch A is removable, local and remote, as soon
  as git proves its tip is an ancestor of some OTHER branch B that exists on the
  remote. Any merge counts; there is no list of integration lines.
  (a) B must be a remote ref, not local-only.
  (b) The same rule applies to B: B is removable only when its own tip is in yet
  another remote branch, so the work always survives somewhere, ending at the
  default branch. Configured special branches (the default branch, release
  lines: the existing protected/special-branch config) are never auto-removed.
- **R2 AUTO-RUN AND INFORM.** The daemon removes R1-proven branches with no
  question asked: the local branch and its worktree when clean, and the remote
  copy too (owner ruling). The expired-scratch sweep is planned under Task 2.8 and is not yet part of the automatic run. The session's
  next prompt carries ONE line saying what was removed. Unmerged work, dirty
  worktrees and anything not proven stay with a person. Remote deletes go
  through the existing safe-delete proof path with a tip re-check before delete.
- **R3 SELECTIVE BLOCKING.** Only when the open pool is over its cap, block only
  starting new work (a new Agent/Task dispatch or a new plan), branch creation,
  and stop. Every other tool call passes. Under the cap, nothing blocks.
- **R4 TRUTH FROM GIT.** The pool is recomputed from git on every check; a
  seat's claim never counts. The "handed over to a running agent" state is
  dropped: a branch is merged (removable), parked (short, bounded, with a
  reason) or open.
- **R5 QUIET.** The pool warning is emitted once when the pool or the branch
  ledger changes, not on every tool call and prompt.
- **R6 ONE EXIT.** A stop over the cap is allowed only when every remaining
  over-cap branch is cited by an OPEN human question in the team's teamchat
  questions room, verified through teamchat on each stop, never the session's
  assertion. The exit lapses when the question is answered or closed. Where
  teamchat is not available there is no exit (block-count fallback as today).

## Known, Accepted Nits

- `branch_stop_gate.py` (about line 489): in warn mode the added context is advisory
  only. Reviewed in `subagent-reports/261211-review-fix-round-opus.md` and left as is.

## Non-Goals

- Any other new coordinator gating.
- Changing how landings happen (Plan 00655 owns merge-commit-only landing).

## Tasks

### Phase 1: Read and map

- [x] ✅ **Task 1.1**: Map the pool and caps (Plans 00558, 00571, 00619), the
  stop and creation guards, the sweep, the safe-delete proof (00206, 00254), the
  park marker (00617, 00624), the running-agent hand-over and the special-branch
  config; record the map in this plan's journal.

### Phase 2: Implement, TDD, one requirement at a time

- [x] ✅ **Task 2.1**: R1 handover predicate (remote holder, transitive, special
  branches never removable), reusing the existing ancestry code.
- [x] ✅ **Task 2.2**: R2 auto-removal (local, clean worktree, remote via the
  proof path with a tip re-check), one line on the next prompt.
- [x] ✅ **Task 2.7**: Review fixes (`subagent-reports/261211-review-639-opus.md`):
  B1 live holder check before a local delete; B2 no hand-over without commits of
  its own, worktree grace; I1 kept count in the one line; I2 proof re-run before
  the worktree goes; the remote proof's patch-id tier on non-default integration
  lines; archive-ref holders (`branches.holder_namespaces`).
- [x] ✅ **Task 2.3**: R3 selective blocking over the cap (dispatch, new plan,
  branch creation, stop). Under the cap the dormant and merged pool refusals are
  advisories; the parked cap is unchanged.
- [x] ✅ **Task 2.4**: R4 drop the running-agent hand-over state from the stop
  gate. Out of scope: `branch_block` keeps its own state.
- [ ] 🔄 **Task 2.5**: R5 pool warning once per pool or ledger change. Partial: the
  Stop gate passes no throttle and SessionStart repeats the full ladder, so the
  warning still prints on every Stop with nothing changed. Finished by
  [Plan 00668](../00668-branch-hook-noise-say-once-and-ledger/PLAN.md) phase 1.
- [x] ✅ **Task 2.8**: R2 expired-scratch sweep in the same automatic run. Taken out
  of the v3.80.0 PR: run as a child process, it needs a bandit suppression only the
  owner may add, and run in-process it prints into the daemon's output. Route: move
  the `scratch-sweep-apply` apply core out of `daemon/cli.py` into a core function
  that returns its result instead of printing, then call it from
  `core/branch_hygiene_runner.py` and add its count to the one line.
  Done: `core/scratch_apply.py` (`apply_expired_scratch`, typed `ScratchApplyResult`,
  prints nothing); the CLI step prints from it unchanged; the runner calls it
  in-process, no new config key (`scratch.untracked_ttl` `"*"` is the off switch).
  Review r1 (`subagent-reports/261211-review-r1-2.8-2.9-opus.md`) fixed: the prompting
  session id is passed in from the hook event (core no longer reads the environment;
  unknown session skips session directories); the automatic run has its own small
  budget and classifies once; `scratch.sweep.auto_apply` (default true) turns the
  automatic delete off; a test for the `"*"` root skipping empty-session removal.
- [x] ✅ **Task 2.9**: `scratch_liveness.finished_quiet_seconds` is read by nothing.
  Either wire it into the liveness classification it was added for (a finished
  background command's directory stays live until this long after it ends) or
  remove the key with a config-changes entry. Raised in the #642 review.
  Done: no config key existed, only the `LivenessInputs` field, and no reader asked
  for `release_finished`. Wired as the opt-in `scratch.finished_quiet_seconds`
  (unset by default, so behaviour is unchanged until a project sets it).
- [x] ✅ **Task 2.6**: R6 teamchat open-question exit for an over-cap stop. Built on
  `teamchat questions --waiting --team <team>` (`TeamchatOwnerWaitBus.waiting_questions`):
  `decide_stop` drops the OVER_CAP findings only when every one is named, as a
  whole token, in a waiting question's headline (`branch_cited`); any failure reads
  as unknown and changes nothing. A loosening exit, so no flag. It works only for the
  coordinator seat (`teamchat questions` refuses any other with exit 11); workers
  keep the block-count fallback.
  Review: `subagent-reports/261211-review-2.6-opus.md` (approve with fixes). Fixed:
  answered/closed questions are not waiting (the real Q18 record keeps a non-null
  `waiting_since_ms`); the base passes the project `team_seat` config to the shared
  resolver; an unreadable team is skipped (unknown only when none can be read); the
  reader runs only when a block would be issued (not in warn mode, not after the
  guard gave way); a redacted or null-headline record is skipped.
- [x] ✅ **Task 2.10**: GitHub #654: `scratch-sweep-apply` never deleted a due plain
  file at the scratch root (the keep-marker `lstat` gave ENOTDIR, read as kept, with a
  traceback). `keep_marker_present` now treats ENOTDIR for a non-directory entry as
  no marker inside and checks only its own name and its ancestors; other errors still
  keep. `pre_push_guard` imports `project_config` from `core/scratch_apply`.
- [x] ✅ **Task 2.11**: Scratch sweep classification: one revision grep per run, not per
  root. `ScanCache` (`core/scratch_repos`) holds hits per (git common dir, revision, root)
  and the live `ls-remote` tips; a session sub-root is derived from its parent root's hits
  by re-matching its own pattern, and any revision or root the cache cannot answer for
  gets the full grep. `scratch-sweep` shares one cache across the main root and the other
  worktrees. Dry `scratch-sweep` on this checkout (5 roots, 188 entries): 64.3 s before
  → 24.4 s after; the report matches except for ages. Review follow-up: only revision
  hits are shared (the working-tree grep always runs, so a reference written mid-walk
  still counts) and the cache is a `classify`/`project_git` parameter passed by the dry
  report only; dry sweep now 15.7 s (64.3 s → 24.4 s → 15.7 s, measured on a later
  checkout state). Tests:
  `tests/unit/core/test_scratch_references_cache.py` (call count, equivalence over
  several roots, a session sub-root, two worktrees and an unmerged branch, fallback).

### Phase 3: Ship

- [x] ✅ **Task 3.1**: Targeted tests, ruff, black --check, mypy on touched files.
- [x] ✅ **Task 3.2**: Config-changes entry under v3.80.0 if a default changes (none
  changed); release callout for the behaviour change.
- [ ] ⬜ **Task 3.3**: PR into main (not merged: main frozen until v3.80.0 ships).

## Success Criteria

- [ ] A branch whose tip is an ancestor of another remote branch is removed
  (local, clean worktree, remote) without a question, and never when the only
  holder is local-only or is itself being removed with no surviving holder.
- [ ] Special branches (default, release lines, protected config) are never
  removed.
- [ ] Under the cap nothing blocks; over it only dispatch, new plan, branch
  creation and stop are blocked.
- [ ] The pool warning appears once per change, not per call.
- [ ] An over-cap stop passes only on open teamchat questions citing every
  remaining branch.
- [ ] Targeted tests and static checks pass; the change sits in the
  pending-release holding area (CHANGELOG Unreleased and the v3.80.0 upgrade
  notes) until v3.80.0 ships (owner folded this plan into v3.80.0).

## Delivery & Milestones

- Plan created.
