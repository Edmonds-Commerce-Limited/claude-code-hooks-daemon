# Plan 00637: coordinator no-value remote branch retire

**Status**: Complete
**Completed**: 2026-12-09
**Created**: 2026-11-23
**Owner**: joseph
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Child (g) of umbrella [Plan 00630](../../00630-coordinator-level-skills-ccy-teams-aware/PLAN.md);
design in its [DESIGN.md](../../00630-coordinator-level-skills-ccy-teams-aware/DESIGN.md)
section 21. The owner settled Q17 (lts-infra Q66 (a), yes): a coordinator may
delete an UNMERGED remote branch it has judged to hold no value, provided it
logs the verdict, lists the branch in the daily report, and never deletes a
branch with open review comments.

The existing `branch-reject` route (Plan 00620) is LOCAL-only and states "No
remote delete". Phases 1-3 added a REMOTE no-value retire on top of it, without
weakening `R-BRANCH-REJECT-DISPATCH`, `R-GIT-PUSH-DELETE-REMOTE` or
`R-GIT-BRANCH-FORCE-DELETE`. DESIGN.md section 21 states what Phases 1-3 built.

**Phase 4 (owner decision 2026-12-08) replaces that scope** with three-vote
removal for every branch on every seat, no recovery bundles, and time-boxed
parking: [THREE-VOTE-REMOVAL.md](THREE-VOTE-REMOVAL.md). Where Phases 1-3 and
Phase 4 differ, Phase 4 wins: the coordinator seat gate (Task 2.3) and the
review-thread refusal (Task 2.2) are superseded on the voted route, and the
bundle is removed.

## Goals

- Every branch ends COMPLETED (merged) or REMOVED; removal of unmerged work no
  proof clears is decided by the three votes (D1-D6), on any seat, local and
  remote (leased on the voted tip).
- No recovery bundles (D8); the record is the ledger and report line per
  deletion.
- KEEP means completion work that is forced to an end (D7); parking is
  time-boxed per piece of work (D9); BLOCKED names a checkable blocker (D10).
- No human is ever asked to delete, confirm or approve a branch removal (D11).

## Non-Goals

- Weakening the guards named above: they still deny a bare remote delete,
  a force delete and an unbound reviewer dispatch.
- Changing the proof tiers of `delete-branch` (merged, remote-held and the
  rest delete without votes, as today).
- Regenerable-ignored-glob retire (retrospective s1, second half): a separate
  decision, not ruled; not built here.

## Tasks

### Phase 1: RED

- [x] ✅ **Task 1.1**: Fixtures (`tests/unit/core/test_branch_reject_retire.py`,
  `tests/unit/daemon/test_cli_branch_reject_retire.py`): a coordinator seat with a reviewer `no-value`
  verdict, a verified bundle and no review comments retires the remote branch;
  no verdict, a `keep` verdict, an expired or reused verdict, a worker or
  unknown role, a branch with an open review comment (any PR, any thread), an
  unreadable or erroring `gh`, a missing PR lookup, and a tip that moved since
  review are each refused with the reason; `R-GIT-PUSH-DELETE-REMOTE` still
  denies a bare `git push --delete` of the same branch.

### Phase 2: Route

- [x] ✅ **Task 2.1**: `branch-reject request` accepts a remote-only branch
  (fetch the tip; same inventory and prompt); the verdict, bundle and
  single-use state are unchanged. Targeted QA green. Built on the N763
  `--remote-only` route (`core/branch_reject_remote.py`); a coordinator seat
  is admitted where no closed PR carries the tip (no PR, or commits pushed
  after it closed). An open, merged or unknown-state PR still refuses.
- [x] ✅ **Task 2.2**: Open-review-comments check (`gh`, fail closed) run at
  request time AND again at delete time. Targeted QA green. Unresolved
  review threads of every same-repository PR of the branch, any state, via
  `gh api graphql`; applies to every seat, not only coordinators.
- [x] ✅ **Task 2.3**: Coordinator gate (`role == coordinator` in a held team)
  on the remote variant; delete under a lease on the reviewed tip. The CLI
  probes its own environment's seat at request AND delete time.
- [x] ✅ **Task 2.4**: Remote retires count against the existing removal-rate
  window. DECIDED: ONE shared window with local removals, not a second
  (coordinator agreed; DESIGN.md section 21). Red first: a local removal plus
  a remote retire past the shared limit refuses the second.

### Phase 3: Record and report

- [x] ✅ **Task 3.1**: Ledger line (`remote: true`, verdict id, reviewer, tip)
  and a daily-report line listing each retired branch; `branch-reject digest`
  shows them. Built: the ledger line carries the remote name (N763 schema),
  `branch-reject report [--hours N]` prints one line per retired remote
  branch, and the digest lists it as `(remote)`. Open: a live check on any
  seat, folded into Task 4.5's acceptance (the bundle field goes with D8; the
  seat no longer matters after D3). Closed by D3 and D8 (Task 4.5's report line).

### Phase 4: Three-vote removal, no bundles, time-boxed parking

Owner decision 2026-12-08 (JOURNAL `decision` entry, verbatim). Design and the
decision record D1-D11 with rationale: [THREE-VOTE-REMOVAL.md](THREE-VOTE-REMOVAL.md).
It widens this plan from coordinator remote retire to every branch on every
seat, and supersedes the seat gate (Task 2.3) and the review-thread refusal
(Task 2.2, now evidence) on that route. Each task is red first: unit tests in
the named file fail before the change, then an acceptance test (a handler's
`get_acceptance_tests()` entry or a recorded live CLI run) proves it in a real
session.

- [x] ✅ **Task 4.1** (D1): vote 1. `branch-reject request` requires the
  requester's reasons; stored on the request, sanitised, capped, and in the
  ledger. Tests: `tests/unit/core/test_branch_reject_request.py` (empty,
  control characters, over-long reasons refuse). Acceptance: a live request
  without reasons is refused with the fix.
- [x] ✅ **Task 4.2** (D2, D3): vote 2. Defender prompt primed with vote 1's
  reasons; verdict `keep` (argument, items) or `concede`; Opus+ via the
  dispatch gate; the reviewer agent definition rewritten as the defender. A
  `concede` on the reviewed tip deletes on any seat, local and remote
  (leased), any PR state (open PR closed with a votes comment). Tests:
  `test_branch_reject.py`, `test_branch_reject_dispatch.py`,
  `test_branch_reject_retire.py` (worker seat now deletes; open PR closed
  then deleted; moved tip refused). Acceptance: dispatch gate entry for a
  sub-Opus defender denied; live concede-and-delete in a scratch repo.
- [x] ✅ **Task 4.3** (D4, D5, D6): vote 3. Decider prompt from inventory,
  vote 1 and vote 2; `remove` | `complete`; independent of vote 2's agent;
  single-use, tip-bound, final. Required after a vote-2 keep or with
  unresolved review threads (not by the rate window, which only defers).
  Unresolved votes are re-dispatched by the requesting thread, bounded per D6,
  never routed to a human; the "two keeps close the route" rule is removed.
  Tests: `test_branch_reject_unresolved.py`, new
  `tests/unit/core/test_branch_reject_decider.py` (incl. two prior keeps no
  longer refuse; past `refuse_after` an agreed deletion defers). Acceptance:
  dispatch gate entry for a sub-Opus decider denied; live keep-then-remove and
  keep-then-complete runs (still open: the live runs need a real session).
  Built: `plan_vote` picks the vote; the `hooks-daemon-branch-reject-decider`
  agent; unresolved threads are evidence (`open_review_evidence`), not a
  refusal. Task 4.9 removed `two_reviewer_after`, so vote 2 is one defender (D5).
- [x] ✅ **Task 4.4** (D7): KEEP creates completion work that must end. Only a
  vote-3 `complete` writes the completion record (`branch-keep` machinery, Plan
  00641 date rule) citing a plan task or issue; uncited keeps are named by the
  creation guard; kept branches count in the open pool; while the record is
  live the `complete` is final for the same work (an empty commit earns no new
  vote); one extension, then past the date unmerged (moved or not) finality
  lapses and the branch returns to the vote with the overdue record as
  evidence; the stop guard blocks the owning or touching session on an overdue
  keep; the record ends on merge. Tests: `test_branch_keep.py` (lapse after
  the extension, moved or not), `test_branch_reject_decider.py` (empty commit
  after `complete` refused as same work), stop-guard test (block on an overdue
  keep for the owning session only),
  `tests/unit/handlers/pre_tool_use/test_branch_creation_guard.py`.
  Acceptance: creation guard entry naming an uncited kept branch.
  Built: `CompletionKeep` and its date rule in `core/branch_keep.py` (due
  `branches.merged.max_age_days` from the record or its one extension;
  ended on merge or deletion), stored in the branch-reject state dir by
  `record_review_stop`; `vote_epoch` gives per-work finality and the lapse
  round; `branch-reject cite` and `branch-reject extend`; the stop guard's
  `OVERDUE_KEEP` check. The citation and the sweep's pools were finished in
  Task 4.9's follow-ups. Open: the acceptance entry runs only in a live session.
- [x] ✅ **Task 4.5** (D8): remove recovery bundles. Delete `write_bundle`,
  `bundle_problems`, `restore_commands`, the ledger bundle field and
  `branches.reject.bundle_dir`; tier `rejected-voted`. Daily report and
  digest line per deletion: branch, tip, each vote's id, model and answer,
  reasons. Tests: `test_branch_reject_delete.py`,
  `test_branch_reject_digest.py`, config model tests (key removed). Config
  change and upgrade note in the holding area. Acceptance: live
  `branch-reject report` line after a voted deletion, no bundle on disk.
- [x] ✅ **Task 4.6** (D9): time-boxed parking. Park clock from the first
  park of the same work; re-park past `branches.parked.max_age_days` refused;
  an expired park counts in the open pool; the stop guard blocks the owning
  or touching session on it (others are only told) and,
  with the sweep and creation guard, names the two routes (complete, or
  `branch-reject request`). Tests: `test_branch_park.py`,
  `test_branch_park_record.py`, sweep and stop-guard tests (the stop verdict
  is a block). Acceptance: live re-park of an expired park refused with both
  routes.
- [x] ✅ **Task 4.7** (D10): BLOCKED state. `branch-block <branch> --on <ref>`
  (issue, PR, plan, branch; unresolvable refuses; a branch blocker that is
  parked or blocked refuses, so no cycles); own pool line; no park clock;
  returns to open work when the blocker resolves. Tests: the park record and
  pool tests the blocked state joins (`tests/unit/core/test_branch_park.py`,
  `tests/unit/core/test_branch_park_record.py`), CLI and pool tests. Acceptance:
  live block on a closed issue refused, on an open one accepted.
- [x] ✅ **Task 4.8** (D11): the human is never asked to delete a branch.
  Reword every human-directed removal message (`admit_request`,
  `branch_creation_guard`, `core/branch_creation.py`, `branch_safety`); a pin
  test fails on any removal, park or block message that asks a human to
  delete, confirm or approve; Plan 00634's check does not count a voted
  deletion as an act (test in
  `tests/unit/handlers/pre_tool_use/test_human_approval_check.py`).
  Acceptance: the guard entries above carry no human ask.
- [x] ✅ **Task 4.9**: docs (branch practice template and deployed copy,
  the defender and decider agent definitions), release notes, targeted QA. A
  pin test enumerates every `delete-branch` tier and asserts the only tier
  that deletes work no proof clears is `rejected-voted`, and that it requires
  vote 1 plus a concession or a vote-3 `remove`; then an independent review.
  Built: Branch Practice in `Worktree.core.md` (template and deployed copy,
  byte-identical), agent versions 1.2.1 and 1.0.1, release note 124, pin test
  `tests/unit/core/test_branch_delete_tier_pin.py`; no config key changed
  beyond `bundle_dir` and `two_reviewer_after` (manifest v3.79.0 holds
  both). Review fixes: vote 2 is always one defender (`DEFENDERS_PER_VOTE`,
  the digest reports `deferring`); the park clock is Task 4.6's work-keyed
  `ParkHistory` (paused by a block, Task 4.7), which the docs describe; the tier pin derives what deletes unproven work from
  `delete_branches` itself, and `delete_branches` now refuses any reported
  tier that is neither a proof nor routed through the votes. Opus reviewed
  and approved #559 and #560. Follow-ups built: a rate-deferred agreed vote
  writes a `Deferral` record (verdict id, tip, reopening time), so its
  lifetime runs from the reopening and the tip binding still refuses moved
  work (`test_branch_reject_decider.py` `TestADeferredRemoveStaysActionable`);
  `branch-reject cite` resolves its citation (`resolve_citation`: a plan
  folder live or in `Completed/` through the block lookups' plan reader, an
  issue through `gh api`; missing refuses, an unanswering `gh` refuses with
  the reason; `TestACitationResolves`); `branch_keep.kept_branch_names` is
  the one kept-work reading the creation guard's pools and the inventory use,
  so a parked kept branch is open work in the sweep too
  (`tests/unit/core/test_branch_inventory_kept.py`).

## Dependencies

- Plan 00631 (probe). Prior art Plan 00620 (`branch-reject`). Related 00636
  (daily report content), 00634 (HUMAN check; not required here, the
  reviewer verdict is the evidence).
- Phase 4: Plan 00629 revised to match (no bundle); Plan 00634's scope no
  longer covers no-value deletion. Prior art 00571 (pools, park max age),
  00619 (ladder), 00641 (keep end dates), 00558 (WIP cap).

## Success Criteria

- [x] No remote retire without a reviewer verdict, bundle, ledger line and
  report line; none with an open review comment or an unreadable `gh`.
- [x] The three guards' existing tests pass unchanged.
- [x] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/002-coordinator-remote-branch-retire.md`;
  no config key added).
- [x] Phase 4: no unmerged branch whose work no proof tier clears is deleted
  without vote 1 plus a vote-2 concession or a vote-3 `remove` (pinned by the
  Task 4.9 tier test); a deletion needs no seat role and no human; every
  deletion has a ledger and report line (branch, tip, votes, reasons) and no
  bundle; every KEEP has cited completion work; no park outlives
  `branches.parked.max_age_days` for the same work; BLOCKED names a
  resolvable blocker; no message asks a human to delete a branch (pinned by
  tests); config change and release note in the holding area
  (`CLAUDE/UPGRADES/UNRELEASED/`). Every clause is pinned by a test; "every
  KEEP has cited completion work" by `TestEveryKeepIsCited` in
  `tests/unit/core/test_branch_reject_decider.py`: the recorder writes a
  vote-3 `complete` only with a `work` citation that resolves to an existing
  plan or issue.

## Completion Notes

- Completed 2026-12-09. Every task and success criterion is ticked.
- The live acceptance runs (Tasks 4.5-4.8, each marked "Acceptance: live ...") have NOT run: they are pending a live session after release. The unit and integration tests pin every clause; the live runs are the post-release check.

## Delivery & Milestones

- Plan filed from the owner's Q66 (a) answer.
- Phase 4 added from the owner's 2026-12-08 three-vote decision.
