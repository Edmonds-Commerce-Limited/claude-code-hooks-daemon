# Plan 00666: branch finished proof shared

**Status**: Complete (2026-12-19)
**Created**: 2026-12-19
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #802 (also #812, #224)
**Target release**: v3.80.7
**Branch**: fix/802-branch-finished-proof

## Overview

Four branch tools answer "is anything left on this branch" differently: `branch-preflight` (the pool report and the
creation guard), `worktree-reap`, `delete-branch` (and every route through `decide_deletions`), and the commit list
`branch-reject request` shows the reviewer. Downstream projects get a branch that one tool calls merged and the
next refuses, with no route left (#802, #812, #224).

The cause is that Plan 00665 moved the delete side to one decision (`core/branch_delete_decision.py`), proven by
ancestry, a live holder, or the superseded tier, and dropped the park and empty-commit tiers. The other tools kept
their own predicates: preflight discounts park markers and accepts the local default, worktree-reap counts raw
`rev-list` and `git cherry`, and branch-reject lists cherry `+` commits.

This plan gives the four tools one verdict with three outcomes, read from the one delete decision. Commits whose tree
equals their single parent's tree hold nothing and are dropped before any outcome is judged.

## The model (coordinator ruling, 2026-12-19)

- **Merged**: the tip, after dropping empty-tree commits, is an ancestor of the live remote default or a live
  declared holder. Ancestry stays the only proof of merged (callout 161 of v3.80.0 is unchanged).
- **Held elsewhere**: every remaining commit is patch-equivalent (`git cherry` plus `git patch-id --verbatim`) to a
  commit on a surviving ref, which is named. This is the existing superseded tier; it is kept.
- **Remaining**: anything else, with the remaining commits listed.

An empty-tree commit is one with exactly one parent whose tree equals that parent's tree, checked against the stored
objects (the existing `core/branch_park.py` shape walk). A merge commit and a root commit are never empty.

## Goals

- One shared predicate, used by `decide_deletions`, worktree-reap, the branch-reject commit list and preflight.
- The same branch gets the same outcome and the same reasons from all four tools.
- A park marker or any other empty-tree commit on top of merged work no longer strands the branch.

## Non-Goals

- No new proof of merged. Patch-equivalence stays "held elsewhere", never "merged".
- No change to the dirty-worktree refusal or the scratch verdict of worktree-reap (#861): only the commit verdict
  changes.
- #224's other half (refusing to park a merged branch) is not in scope unless it falls out for free; parking already
  publishes nothing since Plan 00665 D1.
- Related: Plan 00665 (branch hygiene full solution), whose delete decision this plan extends.

## Tasks

### Phase 1: RED

- [x] ✅ **Task 1.1**: A test matrix over throwaway repositories (bare origin plus work clone): empty commit on merged
  work, park marker on merged work, park marker on work landed in a declared integration line, cherry-picked branch,
  cherry-picked branch checked out in a worktree, merge commit contained and not contained, a real unique commit.
  Each case asserts the outcome and reasons of all four tools, and they must agree.
- [x] ✅ **Task 1.2**: Guard tests that must stay green: a branch with a real unique commit is refused everywhere; a
  dirty worktree is still refused by the reap whatever the commit verdict; the #861 scratch verdict still applies.
- [x] ✅ **Task 1.3**: Rewrite `tests/unit/daemon/test_branch_safety_survivor.py`
  `test_empty_commits_above_a_pushed_surviving_ref_are_unproven` to the new ruling.

### Phase 2: GREEN

- [x] ✅ **Task 2.1**: The shared predicate, on the existing shape walk, in `core/`. `decide_deletions` drops
  empty-tree commits before the default, holder and superseded tiers.
- [x] ✅ **Task 2.2**: Find out why the superseded tier skips a checked-out branch (`branch_delete_decision.py:590`).
  Lift it for the worktree the reap is judging only if the reason is not uncommitted or untracked work. Record the
  reason in the journal.
- [x] ✅ **Task 2.3**: worktree-reap reports the decision's outcome and reasons instead of the raw counts.
- [x] ✅ **Task 2.4**: The branch-reject commit list is the decision's remaining commits.
- [x] ✅ **Task 2.5**: Preflight's park-carried and local-default cases map onto the three outcomes or go; no fix
  line offers a route the decision refuses.

### Phase 3: Ship

- [x] ✅ **Task 3.1**: Release-note callout in the pending-release holding area.
- [x] ✅ **Task 3.2**: PR, independent review, PR CI green; merge after the v3.80.6 release freeze lifts.

## Success Criteria

- [x] For every case in the Task 1.1 matrix, all four tools give the same outcome and reasons.
- [x] A branch whose only commits beyond the default are empty-tree commits is deletable by `delete-branch`.
- [x] No proof of merged other than ancestry exists; the superseded tier is unchanged.
- [x] The release-bound consequence (branches stranded by park markers become deletable) is recorded as a callout in
  the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/007-branch-tools-give-one-verdict-empty-tops-hold-nothing.md`).

## Delivery & Milestones

- Plan filed.
- PR #894: the first independent review's findings were fixed in slice 5.
- Slice 6: delta review fixed. One empty-start rule for the creation guard, the inventory and the sweep (ancestor of
  a target, three-way, read once per tip, unknown holds); refusal tests assert a refusal; `--superseded-by` judges by
  empty tree; dead park walk removed. Report: `subagent-reports/slice6-report.md`.
- Third review: nothing blocking. Slice 7 (ef7133387): a reflog commit entry of an empty-tree commit is never work,
  so a young empty branch rebased or reset onto a moved default stays held; real work, even rebased, still ends the
  grace. Test: `tests/unit/core/test_branch_empty_start_rewritten.py`.
- Slice 7 review (.2), fixed in 8ee802dc8: a content commit only the reflog holds (reset or rebase left it behind)
  keeps a young empty branch held, never offered; the inventory reads it for the judged branch only (da08a8f34).
- Merged: PR #894, merge commit f745bd399. #802, #812 and #224 stay open, each with a "fixed in main, awaiting the
  v3.80.7 re-run" comment; they close on the client's re-run evidence after the release.
