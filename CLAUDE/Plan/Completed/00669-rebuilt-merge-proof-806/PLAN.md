# Plan 00669: rebuilt merge proof (#806)

**Status**: Complete (2026-12-22)
**Created**: 2026-12-21
**Owner**: dev
**Priority**: High
**GitHub Issue**: #806
**Recommended Executor**: Opus
**Execution Strategy**: Single-threaded

## Overview

`delete-branch` could not prove a `ci/<topic>` branch whose only commit the default
lacks is a merge commit: its first parent is an older default tip, its second parent is
already on the default, and the default later landed the same topic through another
merge. `git cherry` skips merges, so the superseded proof searched every live branch,
found nothing, and ran out of its time budget. One downstream batch refused 13 of 15
branches this way, which blocked an estate-wide sweep.

The fix decides that shape without any search. If every unique commit is a two-parent
merge, both parents are ancestors of the default, and the merge's tree is exactly what
`git merge-tree --write-tree` builds from those parents, then the merge holds nothing a
person wrote, so the default holds every line of it. The proof is `superseded`, held by
the default, and worded as a rebuilt merge. Anything else still goes to the search:
an octopus, a conflict resolved by hand, a change folded into the merge, a parent the
default lacks, or a plain commit beside the merge.

## Goals

- A merge rebuilt exactly from parents on the default is proven held by the default,
  locally and remotely, with no patch-equivalence search.
- An evil merge, an unlanded parent or a plain commit beside the merge stays unproven.

## Non-Goals

- #1039 part 2 (fair share of the batch budget) and the #806 branch that times out even
  alone. Both are carried by [Plan 00671](../../00671-batch-proof-time-fair-share-1039/PLAN.md).
- #1004's own-copy wording, which waits on this fix and a downstream re-run.
- Falling back to a conceded vote after a timed-out proof (a separate ask on #806).

## Tasks

### Phase 1: Proof

- [x] ✅ **Task 1.1**: RED tests in
  `tests/unit/core/test_branch_delete_decision_rebuilt_merge_806.py`.
- [x] ✅ **Task 1.2**: `utils/clean_merge.py` (`is_clean_merge`, shared with
  `branch_park`'s #1012 check, which ran the same `merge-tree` comparison inline);
  `_all_rebuilt` in `core/branch_delete_decision.py` runs it before the holder search, and
  `DeleteDecision.rebuilt_merges` carries the wording.
- [x] ✅ **Task 1.3**: Independent read-only review by seat .2 (Opus 5.5): OK after F1;
  F1-F3 done, notes in this plan's journal.

## Success Criteria

- [x] The new tests and the neighbouring proof tests pass; batch CI is green on the
  release branch. (v3.80.14 was cut on a green release gate.)
- [x] The fix ships in v3.80.14 and its entry sits in the pending-release holding area
  until then. (2df6602c2 is in tag v3.80.14. The entry moved from the holding area to
  `UPGRADES/v3/v3.80.13-to-v3.80.14/release-notes/delete-branch-proves-rebuilt-merges.md`.)
- [x] Downstream re-runs the #806 shape (and #1004) on v3.80.14. (A client seat, 22 Dec:
  17 of 20 superseded `ci/*` branches proven and deleted. The rest were filed as #1038,
  chained rebuilt merges, fixed for v3.80.15, and #1039, batch time-outs. Part 1 of #1039
  is in v3.80.15; part 2 and the one branch that times out alone are v3.80.16. #806 stays
  open on those.)

## Delivery & Milestones

- Fix 67369ed09 and review follow-up 6f6e2eba2 on `fix/806-rebuilt-merge-proof`, merged
  into `release/3.80.14` as 2df6602c2.
