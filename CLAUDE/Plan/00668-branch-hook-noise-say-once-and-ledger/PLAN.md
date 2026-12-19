# Plan 00668: Branch-hook noise: say a branch state once, and the branch ledger (#391)

**Status**: Not Started
**Created**: 2026-12-19
**Owner**: dev
**Priority**: High
**GitHub Issue**: #391
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

Owner rules (2026-12-19): a branch proven to need keeping must not cause continuous hook noise, seats must not spend tokens re-reading branch state that has not changed, and the branch ledger from #391 is part of the solution.

Field evidence from four seats in three teams, gathered the same day:

- Seats that work only on the default branch see almost no branch text.
- Seats that work on branches get the same blocks on every Stop with nothing changed, about 1.6 KB each time:
  - the pool ladder (`BRANCH POOL ... WARNING`), which names another seat's branch or the branch being landed;
  - the `Branch handed over` line for every open pull request;
  - the `Branch left behind (advisory): detached worktree` line, including a false positive (#904).
- Seats also report:
  - the parked-pool warning naming the same old branch all session;
  - `Dormant branches are blocking new work`, about 2.7 KB, before tool calls;
  - `Branch hygiene: removed nothing; kept N` on most prompts;
  - the `The limit exists so work FINISHES ... Valid routes` paragraph, about 1.3 KB, in SessionStart and in several block messages;
  - `UNREAPED BACKGROUND WORK` on every Stop while a sub-agent runs.
- Merged worktrees that need several reap passes keep producing left-behind noise. Regenerable caches, run logs and symlinks pointing outside the worktree are refused as "would lose" (#696), and a HEAD held only by an equivalent commit is refused as well (#832, #887).

`branch-park`, `branch-keep` and `branch-block` already record a reason, and the stop guard honours them until they lapse. The ladder and the advisory lines ignore all three records.

Phase 1 is the slice .4 builds for v3.80.7 on `fix/391-stop-branch-noise`, and this plan ships in the same pull request. Later phases build the ledger.

## Relationship to earlier plans

- **Plan 00656 R5** ("the pool warning is emitted once when the pool or the branch ledger changes") is approved, and its Task 2.5 is ticked done. But the Stop gate passes no throttle (`branch_stop_gate.py`), and the SessionStart report repeats too. Phase 1 completes R5 for those events. This plan's pull request marks 00656 Task 2.5 partial and points here.
- **Plan 00619** repeats the warning at 90 percent of cap on every tool call and prompt, by design. The owner's rule of 2026-12-19 supersedes that: the 90 percent level is said once and again only on change, like every other level. The cap block at 100 percent is unchanged.

## Goals

- Every hook event says a given branch state once, and again only when it changes.
- A branch with a live park, keep, block or ledger record is never named by an advisory.
- A branch-working seat with nothing changed receives no branch text at Stop, measured in characters before and after.
- A ledger in which each kept branch has a reason, a review-by date and liveness the daemon checks itself, so keeping a branch is an evidence-backed state, not a repeated warning.

## Non-Goals

- No change to any blocking decision: a refused branch creation, a dirty worktree at stop or unpushed commits still deny exactly as today.
- No new route to delete a branch.
- The "could not be judged" budget line stays with #767.

## Tasks

### Phase 1: Say once, then only on change (v3.80.7, .4)

- [ ] ⬜ **Task 1.1**: Measure first. On a branch-working seat, record the branch characters per Stop, SessionStart, UserPromptSubmit and PreToolUse with nothing changed. Record them in the pull request.
- [ ] ⬜ **Task 1.2**: The Stop pool ladder (`branch_stop_gate.py`) uses a per-session throttle: an unchanged pool says nothing, and a change in count or named branch says it once.
- [ ] ⬜ **Task 1.3**: The `Branch handed over` and `Branch left behind` lines get the same per-session dedup.
- [ ] ⬜ **Task 1.4**: The ladder and the left-behind lines never name a branch with a live park, keep or block record.
- [ ] ⬜ **Task 1.5**: `UNREAPED BACKGROUND WORK` (`teammate_reap_advisor.py`) is said once per sub-agent.
- [ ] ⬜ **Task 1.6**: The SessionStart branch report gives a short form when nothing changed since the last start.
- [ ] ⬜ **Task 1.0**: In Plan 00656, mark Task 2.5 partial (done for prompts and tools, not for Stop and SessionStart), with a pointer to this plan.
- [ ] ⬜ **Task 1.7**: Tests: with 11 open branches and no change, a second Stop adds 0 branch characters, and a new branch or a pool change shows once. Measure again and record the after figures.

### Phase 2: The same rule on prompt and tool events (also v3.80.7, same pull request)

Coordinator decision (2026-12-19): moved into the v3.80.7 slice, because prompt and tool-call noise is the largest share measured (lts-infra.2: about 2.7 KB of dormant-branch text before tool calls, about 1 KB of ladder on most prompts).

- [ ] ⬜ **Task 2.0**: Find and fix why the prompt and tool-call ladder repeats although `LadderThrottle` (`core/branch_ladder.py`, Plan 00656 R5) should hold it. Hypotheses to test, in order:

  - The throttle's ledger is the pool count plus every branch name in the pool, including other seats' short-lived agent branches. Any branch created or removed anywhere re-arms it. Evidence: this seat's own ladder flipped between 10 and 11 of 12 several times an hour, from branches it never touched.
  - `SESSION_THROTTLE` is per daemon process, so every daemon restart re-arms it.
  - The level wobbles at a threshold, so warn and strong alternate.

  The fix keys the throttle on what the reader can act on (the level, and the seat's own branches), not on every name in the pool. A regression test churns another seat's branch and expects no new ladder.

- [ ] ⬜ **Task 2.1**: The UserPromptSubmit `Branch hygiene: removed nothing` line and the PreToolUse pool and dormant-branch advisories follow the Phase 1 rule.

- [ ] ⬜ **Task 2.2**: The repeated `The limit exists so work FINISHES` paragraph is given once per session; later block messages cite the rule ID instead of repeating it.

- [ ] ⬜ **Task 2.3**: The parked-pool warning never repeats an unchanged count and named branch.

### Phase 2b: Park never writes onto the branch (v3.80.7, same pull request)

Owner ruling (lts-ops Q145, via the coordinator, 2026-12-19): a park commit on the branch is a major defect, and no-commit parking becomes the default in v3.80.7. It was raised in #211, #224 and #810. Each time the readers were taught to skip the marker, but the write was never stopped. A record-only park already exists (`branch-park --no-commit`, `branches.park.commit: false`); only its default was never flipped.

- [ ] ⬜ **Task 2b.1**: `branches.park.commit` and `branches.park.push` default to false, and `branch-park` with no flag writes only the git-config record: the tip is untouched and nothing is pushed. `--commit` stays as an explicit opt-in. The same applies to `--clear`.
- [ ] ⬜ **Task 2b.2**: Every reader of a park (inventory, pools, the stop guard, preflight, the ladder) honours the config record exactly as it honours a marker. The readers keep skipping old markers (#894).
- [ ] ⬜ **Task 2b.3**: Check whether the branch-reject keep verdict, `branch-keep` or `branch-block` writes anything onto the branch. If any does, it records outside the branch in the same release.
- [ ] ⬜ **Task 2b.4**: Upgrade guide and config-changes entry for the default flip. A callout says that a no-commit park is local to its clone, and that existing marker commits stay harmless because the readers skip them.
- [ ] ⬜ **Task 2b.5**: Regression tests: a default park leaves the tip and the remote unchanged; a parked, merged branch is deleted by `delete-branch`. The pull request addresses #810 and #653.

### Phase 3: The branch ledger (#391)

Coordinator decision (2026-12-19), answering the owner's question about a single source of truth: the ledger lives on the `plans` meta branch of Plan 00649, so every clone reads one copy. Phase 3 therefore depends on Plan 00649 Task 2.3 (this repository switched on, `origin/plans` pushed), which needs PR #671 merged; #671 is assigned to the dc seat. Until then, the v3.80.7 park record (Phase 2b) stays in git config behind the single read and write interface in `core/branch_park.py`, so moving it onto `plans` is a store swap with no change to its readers.

- [ ] ⬜ **Task 3.1**: Design note. Decided: the ledger lives on the `plans` branch. Still to settle: how it relates to the park, keep and block records (one store or a view over them), how a git-config park from v3.80.7 migrates onto `plans`, and its fields:

  - kind;
  - owner;
  - one-line value and its reference (plan, issue or pull request);
  - review-by date;
  - the daemon-read facts: tip, last commit, worktree, dirty or not;
  - the last acknowledgement and its evidence.

  .4 reviews the note before any code.

- [ ] ⬜ **Task 3.2**: `hooks-daemon branch-ack <branch> --value <text> --ref <plan|issue|pr>`: accepted only when a daemon-checked liveness test passes (a recent commit, an open pull request, a live worktree in use, or a named blocker that is still open).

- [ ] ⬜ **Task 3.3**: An acknowledged branch is silent on every hook event until its review-by date passes or its liveness test fails. Then it is named once, with the reason it lapsed.

- [ ] ⬜ **Task 3.4**: `branch-preflight` and the SessionStart report list ledger entries by state: live, due for review, lapsed.

### Phase 4: Open questions from #391

- [ ] ⬜ **Task 4.1**: Record what in #391 is still undecided, for example the liveness thresholds, who may acknowledge another seat's branch, and whether park and keep fold into the ledger. Settle each with the coordinator before Phase 3 code.

## Risks

- A dedup that keys on the wrong state can hide a real change. The tests cover count, named branch and record lapse separately.
- A per-session memory that is lost on daemon restart repeats one message after the restart. That is acceptable.

## Success Criteria

- [ ] On a branch-working seat with nothing changed, a Stop adds 0 branch characters (before and after figures recorded in the pull request).
- [ ] No advisory names a branch with a live park, keep, block or ledger record.
- [ ] Every blocking decision is unchanged (existing tests pass).
- [ ] A default `branch-park` changes no branch tip and pushes nothing.
- [ ] A callout for each phase is written in the pending-release holding area, `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Phases 1, 2 and 2b: v3.80.7 (target 2026-12-19), with .4's pull request for #391.
- Phase 3: after Plan 00649 Task 2.3 (PR #671, dc seat).
- Phases 2 to 4: scheduled by the coordinator after v3.80.7.
