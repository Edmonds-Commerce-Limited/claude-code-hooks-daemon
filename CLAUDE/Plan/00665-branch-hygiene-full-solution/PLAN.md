# Plan 00665: branch hygiene full solution

**Status**: In Progress
**Created**: 2026-12-13
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

The owner's direction (2026-12-13): branch hygiene needs a complete solution, not another partial fix, and the
v3.80.0 release waits for it. This plan does three things. It lists every open branch and worktree hygiene gap, from
the issue tracker, the plans, the niggle ledgers and the warnings the daemon prints on a working estate. It defines the
complete solution as acceptance criteria a test or a measured week can check. And it gives each gap a status: already
fixed (with the commit), ready on a held branch, needs building, or waiting on an owner decision.

Plan 00656 (the owner-approved spec for merged branches, In Progress) already covers removing branches that git proves
are merged into another remote branch, and capping the open pool. This plan does not re-specify 00656's requirements.
It references them, and adds the gaps 00656 does not cover.

## Owner rules (verified, 2026-12-13)

- **Merged means done and safe.** A remote branch whose tip is provably an ancestor of the remote default branch MUST be
  deletable, with no backup, archive or restore route. Unmerged branches stay refused.
- **A full solution before the release.** No partial release of branch hygiene work.

## Must-haves for v3.80.0

- **M1. Merged remote branches are deleted, with no backup.** The destructive-git guard allows a remote branch delete
  when the branch's tip is an ancestor of the remote default branch, fetched fresh and checked by ancestry, never by
  name. The branch sweep and the cleanup tools then delete merged remote branches automatically. No backup, archive
  ref or restore step on this path. An unmerged branch stays refused.
- **M2. Parking never publishes.** `branch-park` and `branch-park --clear` write a commit and push by default
  (`branches.park.push: true`), and ignore `branch.<name>.pushremote`. That put a held, unpublished branch on the
  public remote on 2026-12-13. Parking and unparking must never push a branch that is not already on the remote, and
  must honour `pushremote`. The pool warnings must not tell an agent to run a command that pushes.
- **M3. A human-approval path for an accidentally published unmerged branch.** A verified questions-room line from a
  team human authorises deleting one named remote branch whose content is preserved elsewhere, at one stated tip.
  Today neither the guard nor `delete-branch --remote-only` accepts a human approval, and the only other route, the
  no-value vote, would misstate a branch that holds value.

## Gaps

The gap table, one row per gap with its source and status (fixed, held, build or owner), and the owner decisions it
needs: [GAPS.md](GAPS.md). Must-haves: M1 is gap A1, M2 is D1, M3 is A6.

## Acceptance: what "full solution" means

Each line is checked by a test or a measurement.

- **A1. A finished unit leaves nothing behind.** After a seat merges a unit, no merged branch remains, local or remote,
  and no worktree of that unit remains, with no human step. Test: an end-to-end fixture with a bare remote, which
  merges a branch and runs the daemon's own cleanup, then asserts zero merged refs and zero leftover worktrees.
- **A2. Merged remote branches go automatically, unmerged ones never do.** Test: a merged tip on the remote is deleted
  with no backup ref created anywhere. An unmerged tip, a stale tracking ref and a name-only match are each refused.
- **A3. Agents clean up after themselves.** When an agent stops, each branch or worktree created for it ends in exactly
  one of three states: merged and removed; recorded as handed to a named lane's open pull request; or filed for the
  removal vote. Test: an agent-stop fixture for each state, plus one asserting that no fourth outcome (an unrecorded
  agent branch, local or remote) is possible.
- **A4. Parking is local and bounded.** Test: parking and unparking an unpublished branch push nothing, and
  `pushremote` is honoured. A park past its maximum age is surfaced once, with a fix that pushes nothing.
- **A5. Pools stay under their caps without manual work.** Measured: on this repository and one client project, a week
  of normal work shows no pool warning, and no branch creation is refused.
- **A6. Detached, prunable and nested worktrees are handled.** Three tests:
  - A6a: a detached worktree holding the only copy of a commit is named at stop.
  - A6b: a prunable worktree's commits are named before git prunes it.
  - A6c: a nested foreign clone is never counted in, or acted on by, this project's pools.
- **A7. Every refusal names a fix that loses nothing and publishes nothing.** The refusals are the rule IDs
  R-BRANCH-WIP-CAP, R-BRANCH-DORMANT, R-BRANCH-PARKED-POOL, R-BRANCH-MERGED-POOL, R-BRANCH-STOP-GUARD,
  R-BRANCH-SUBAGENT-STOP-GUARD and R-GIT-PUSH-DELETE-REMOTE, plus the session-start pool report. Test: a table-driven
  fixture runs each one's fix line and asserts that it neither deletes unmerged work nor pushes an unpublished branch.
  A new branch-hygiene rule ID fails the test until it is added to the table.
- **A8. Dogfood: the daemon removes its own published leftover.** Owner, 2026-12-13: "this is yours to fix, get the
  code merged and then this is dog fooding". Check: once v3.80.0 merges into main, the remote branch
  `guard-certain-roots` (published in error by an unpark) is deleted by the daemon's own merged-remote-branch removal,
  with no human click and no backup ref. Confirmed when the GitHub API returns 404 for that branch.

## Tasks

### Phase 1: Audit (this plan's first deliverable)

- [x] ✅ **Task 1.1**: Inventory every gap from issues, plans and ledgers
  (`subagent-reports/261213-inventory-sources.md`).
- [x] ✅ **Task 1.2**: Check each gap against main and the held branches, and capture the live estate's numbers (folded
  into [GAPS.md](GAPS.md); the raw survey cites private coordination material and stays out of the repository).
- [x] ✅ **Task 1.3**: Fill the gap table, each with its status and source ([GAPS.md](GAPS.md)).

### Phase 2: Build the must-haves (TDD, one gap per unit)

- [x] ✅ **Task 2.1**: M2 first, since it can publish unreleased work. Tests: park and unpark of an unpublished branch
  push nothing; `pushremote` honoured; pool-warning fix lines push nothing. Merged into `release/3.80.0` (7e9d379f5).
- [x] ✅ **Task 2.2**: M1. Tests as in A2: no ref created by a merged delete; a runner-level delete with its report line;
  the lease refusing a moved tip on the runner path. Merged into `release/3.80.0`; A1 and A13 followed (220b2ce45).
- [x] ✅ **Task 2.3**: M3 (O4 ruled), merged into the release line at `80b311a67`. Tests: a verified line for exactly one branch and one tip allows the delete. A line naming
  another branch or tip, an unverified line, or a branch whose content exists nowhere else is refused.

### Phase 3: The remaining gaps

- [ ] 🔄 **Task 3.1**: One unit per "needs building" row in the gap table, each with its failing test first. Set 1:
  A1, A13, A2, A6 and B10 merged. Set 2: groups A, C and D, C8, G9, N979 with the multi-name delete, the
  GraphQL route, and the acceptance builds for A1, A3 and A7 merged (release tip a06ba1eab). Set 3 (v3.80.18):
  S1 to S6, ranked by worktrees freed (measured first, then unmeasured); see GAPS.md.
- [ ] 🔄 **Task 3.2**: Set 3: done-worktree reap (owner direction 2026-12-23: a worktree that is done is done and
  must be cleaned up). Design: [DESIGN-done-worktree-reap.md](DESIGN-done-worktree-reap.md).
  - [ ] 🔄 **3.2a** Red tests
  - [ ] ⬜ **3.2b** Review of the red tests
  - [ ] ⬜ **3.2c** Implementation
  - [ ] ⬜ **3.2d** Review of the implementation
- [ ] ⬜ **Task 3.3**: The hygiene unit after the guard group (#1131, #1073, #1140, #644, #903, #895, #1123, #1126,
  #1127, #1026), red tests first, by the agreed rows in [RED-LIST-hygiene-unit.md](RED-LIST-hygiene-unit.md).
- [ ] ⬜ **Task 3.4**: The reap and a tip the default branch does not hold (#807). Design:
  [DESIGN-reap-remote-held-tip.md](DESIGN-reap-remote-held-tip.md).

### Phase 4: Prove it

- [ ] 🔄 **Task 4.1**: The end-to-end fixtures for A1 to A7. The A1 end-to-end, A3 three-states, A6c pools and A7
  table fixtures are merged; the re-walk on a06ba1eab is in progress.
- [ ] ⬜ **Task 4.2**: The measured week for A5, on this repository and one client project.

## Success Criteria

- [ ] A1 to A7 each pass: their tests in the suite, and the measured week for A5.
- [ ] A8 holds: the live check after v3.80.0 merges.
- [ ] M1, M2 and M3 ship in v3.80.0.
- [ ] Every gap in the table is fixed, or carries an owner decision recorded in this plan.
- [ ] The change sits in the pending-release holding area until the release ships it.

## Delivery & Milestones

- Plan created on `plan/branch-hygiene-full-solution`.
