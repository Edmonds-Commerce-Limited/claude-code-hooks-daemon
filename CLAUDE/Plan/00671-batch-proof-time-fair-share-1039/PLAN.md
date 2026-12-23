# Plan 00671: batch proof time fair share 1039

**Status**: In Progress
**Created**: 2026-12-22
**Owner**: dev
**Priority**: Medium
**GitHub Issue**: #1039 (part 2), #806
**Recommended Executor**: Opus
**Execution Strategy**: Single-threaded

## Overview

`delete-branch` over many branches gives all their superseded proofs one time budget,
`Timeout.CHAIN_DEADLINE_DEFAULT`, set once for the batch in
`core/branch_delete_decision.py`. Each later branch gets only what the earlier ones
left, so a large batch can spend the whole budget on its first branches and refuse the
rest unjudged. In two client re-runs on v3.80.14, 5 of 20 and 12 of 14 branches were
refused this way, and nearly all of them finished when run alone. Part 1 of #1039, in
v3.80.15, made the refusal say that the batch budget ran out and that a smaller batch
can finish. This plan is part 2: a batch must not starve its tail.

It also carries #806's lone time-out, which still happens on v3.80.15. Run alone, a
local branch whose one unique commit is held nowhere was refused because "the superseded
proof ran out of its time budget", when the true answer was a plain "not merged". The
chains of rebuilt merges were proven by #1038 in v3.80.15. #806 stays open until a
v3.80.16 re-run shows no lone time-out.

## Goals

- In a batch, no branch is refused for time before the slice ceiling, so a branch that is
  proven alone within the ceiling is also proven in a batch. A refusal at the ceiling
  names the ceiling, never the batch budget.
- A single branch whose proof runs long is either proven or refused with a reason that
  names its shape, never refused only for time when it is alone. A branch whose answer
  is a plain "not merged" (a unique commit with no patch-equivalent on any holder) is
  refused as not merged early, without first using up the budget.

## Non-Goals

- Raising the batch budget itself. That is only a fallback, chosen in Task 1.2 if a floor
  or a resumable batch is rejected.
- The part 1 wording, which shipped in v3.80.15.

## Tasks

### Phase 1: Design

- [x] ✅ **Task 1.1**: Measure how proof time is spread across the branches of a large
  batch, using a fixture of rebuilt merges and plain superseded branches. Result:
  [MEASUREMENT.md](MEASUREMENT.md).
- [x] ✅ **Task 1.2**: Design chosen by the coordinator (2026-12-22), following the owner's
  word that time limits must never stop a large batch: a **resumable** batch, not only a
  per-branch floor. Each branch's verdict is recorded against its tip; each run takes
  the next slice within the budget; the cheap "no holder has any patch-equivalent" check
  runs first, so a plain "not merged" never uses up the budget.
- [x] ✅ **Task 1.3**: Design note, [DESIGN.md](DESIGN.md), sent to the coordinator
  (2026-12-22): the record's location, invalidation and progress reporting, with the
  scratch scan in the same design. The research behind it is in
  [subagent-reports/proof-and-scratch-state.md](subagent-reports/proof-and-scratch-state.md).
- [x] ✅ **Task 1.4**: Seat .2 reviewed DESIGN.md on Opus for data loss, twice. Its
  findings are folded in, around the invariant that a saved record may save time or
  cause a refusal but never by itself allow a delete. The coordinator approved the
  design to code (2026-12-22). Build order: after #895, #1050 and #1051.

### Phase 2: Build

- [x] ✅ **Task 2.1**: Red tests: a batch whose first branch would use the whole budget
  still has every branch judged by re-runs, with no holder check repeated.
- [x] ✅ **Task 2.2**: Implement the ruled design: the plain-no check, then the
  holder-check record and resume in `branch_delete_decision.py`, then CLI slices until
  every branch is judged.
- [x] ✅ **Task 2.3**: Red tests, from the lone time-out shapes on #806 and with no client
  branch names: a single branch with a long proof is proven or refused with a reason
  that names its shape, never refused only for time; and a branch with one unique
  commit held nowhere is refused as "not merged" well inside the budget.
- [x] ✅ **Task 2.4**: Independent read-only review by seat .2 on Opus. Approved at
  `eb794f85d` (2026-12-22): no delete route trusts a record
  ([LIVE-RECHECK.md](LIVE-RECHECK.md)); the holder-tip race it found is fixed red first.
- [x] ✅ **Task 2.4a**: Slice escalation, from the Task 1.1 finding that a slice budget below
  the batch's fixed cost stalls the loop: [SLICE-ESCALATION.md](SLICE-ESCALATION.md),
  ruled by the coordinator (2026-12-22). Reviewed by .2 as a design change, then built
  red first (branch `fix/00671-escalation`; profile in MEASUREMENT.md). Second review by
  .2 approved at `70038c744` (2026-12-22): the hook routes share one batch deadline, and
  the walk credit is capped at the ceiling.
- [x] ✅ **Task 2.5**: Before the v3.80.16 cut, not after: make the holding-area release
  test (`tests/integration/test_suite_passes_on_a_released_unreleased_tree.py`, inner
  cap `RUN_TIMEOUT_SECONDS = 900`) faster, or give it a budget that follows the suite,
  red first. It took 627 s and 558 s in one v3.80.15 release CI round, then 675 s and
  900.75 s (failing at the cap) in the next, and 832 s on that round's re-run. Its
  time-out also reports under the staged-content headline, which names the wrong
  cause; the fix names the time-out. Coordinator ruling: its own small PR, after #895,
  reviewed by .2. Landed on `release/3.80.16` (2026-12-22): a time-out reports as one,
  and the cap is 200 s per reader file, load-scaled and clamped to one hour.
- [x] ✅ **Task 2.6**: Scratch retire on the sweep's cursor, with per-entry walk records
  (with #1051). Approved by .2 at `03b2e24ce` (2026-12-22): a record proves the whole
  entry tree unchanged, and no record is written when a checked timestamp is within the
  2 s racy window of the walk.
- [x] ✅ **Task 2.7**: After the rest, and shipping in this plan (coordinator ruling): a
  per-entry cap on the daemon pass so one large entry cannot starve its siblings, with
  every budget stop routed to the CLI sweep (cursor design in
  [ENTRY-CURSOR.md](ENTRY-CURSOR.md) superseded by measurement,
  [STUCK-ENTRIES.md](STUCK-ENTRIES.md)). Measured: 14 STUCK at the daemon budget, all on
  the deadline; all 584 entries across 66 roots walked whole at the CLI budget. Built in
  `a3e212893` (the cap and the route), `ebaf3d69f` (the deferral names the CLI sweep) and
  `154f3cee3` (the daemon's hygiene line names a STUCK entry, red first at `ae4c2847e`).

## Success Criteria

- [ ] Red tests for both goals pass, and batch CI is green on the v3.80.17 release branch.
- [ ] The fix ships in v3.80.17, with its entry in the pending-release holding area
  `CLAUDE/UPGRADES/UNRELEASED` until then.
- [ ] A client seat re-runs a large batch, and the lone branches, on v3.80.17. #1039 and
  #806 close only after that re-run.

## Delivery & Milestones

- Task 2.5 ships in v3.80.16. The rest of the build (Tasks 1.1, 2.1 to 2.4, 2.6 and 2.7)
  is the first item of v3.80.17, by coordinator ruling (2026-12-22): the line does not
  wait for it, so its security change and client fixes ship first.

- Part 1 of #1039 (refusal wording) is in `release/3.80.15`, outside this plan.
