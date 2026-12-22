# Plan 00671: batch proof time fair share 1039

**Status**: Not Started
**Created**: 2026-12-22
**Owner**: dev
**Priority**: Medium
**GitHub Issue**: #1039 (part 2)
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

#806 is closed and is not a condition of this plan. The reporter's v3.80.15 re-run left
no reported failure: the chains were proven by #1038, and the one branch that had timed
out alone got a correct "not held" refusal in 28 s. This plan is hardening of the batch
budget, so that a large batch does not starve its tail.

## Goals

- In a batch, no branch is refused for time before it has had a fair share of the budget,
  so a branch that is proven alone within its share is also proven in a batch.
- A single branch whose proof runs long is either proven or refused with a reason that
  names its shape, never refused only for time when it is alone.

## Non-Goals

- Raising the batch budget itself. That is only a fallback, chosen in Task 1.2 if a floor
  or a resumable batch is rejected.
- The part 1 wording, which shipped in v3.80.15.

## Tasks

### Phase 1: Design

- [ ] ⬜ **Task 1.1**: Measure how proof time is spread across the branches of a large
  batch, using a fixture of rebuilt merges and plain superseded branches.
- [ ] ⬜ **Task 1.2**: Choose between a per-branch floor (budget / branches remaining,
  with unused time carried forward) and a resumable batch, and ask the coordinator for
  a ruling before building. A floor keeps one command; a resumable batch needs state.

### Phase 2: Build

- [ ] ⬜ **Task 2.1**: Red tests: a batch whose first branch would use the whole budget
  still proves a later branch that fits within its share.
- [ ] ⬜ **Task 2.2**: Implement the chosen design in `branch_delete_decision.py`.
- [ ] ⬜ **Task 2.3**: Red test, from the lone time-out shape recorded on #806 (closed)
  and with no client branch names: a single branch with a long proof is proven or
  refused with a reason that names its shape, never refused only for time.
- [ ] ⬜ **Task 2.4**: Independent read-only review by seat .2 on Opus.
- [ ] ⬜ **Task 2.5**: Before the v3.80.16 cut, not after: make the holding-area release
  test (`tests/integration/test_suite_passes_on_a_released_unreleased_tree.py`, inner
  cap `RUN_TIMEOUT_SECONDS = 900`) faster, or give it a budget that follows the suite,
  red first. It took 627 s and 558 s in one v3.80.15 release CI round, then 675 s and
  900.75 s (failing at the cap) in the next, and 832 s on that round's re-run. Its
  time-out also reports under the staged-content headline, which names the wrong
  cause.

## Success Criteria

- [ ] Red tests for both goals pass, and batch CI is green on the release branch.
- [ ] The fix ships in v3.80.16, with its entry in the pending-release holding area
  `CLAUDE/UPGRADES/UNRELEASED` until then.
- [ ] A client seat re-runs a large batch on v3.80.16, and #1039 closes only after that
  re-run. #806 already closed on the reporter's v3.80.15 re-run and is not a condition
  here.

## Delivery & Milestones

- Part 1 of #1039 (refusal wording) is in `release/3.80.15`, outside this plan.
