# Slice 6 report: delta review fixes

Venv `untracked/scratch/v313`; targeted pytest, ruff, black, mypy only. Each fix is its own commit, pushed at once.

## Commits (on `fix/802-branch-finished-proof`)

1. `a1e47504e` Refusal tests (finding 2): `tests/support/commit_refusal.py` `assert_commits_refused` requires None or a
   `CommitVerdict` with a non-empty reason (an empty reason clears the reap commit rules). Used in
   `test_live_default_rewound.py` and `test_automatic_routes_owner_model.py`.
2. `234fde000` Finding 5: `branch-park --superseded-by` judges `superseded..tip` by `walk_range` (every commit an
   empty-tree commit). Tests: a generic `--allow-empty` commit above the superseding ref is accepted, a content commit
   is refused. Removed dead `ParkWalk`, `walk_park_range`, `_park_bodies_match`, `is_park_message`.
3. `05b61a9a5` Stale test found while running the wider targeted set: `test_remote_delete_proof_remote_default.py`
   `test_interleaved_cherry_picks_...` failed on the branch head and passes on base `f985b0c7e`, so an earlier slice
   introduced it. Park markers over cherry-picked commits are empty top commits, so "held elsewhere" is the PLAN.md
   model; the test now asserts that. Not a contradiction of the model.
4. `060320d3b` Findings 1, 3, 4 (one rule, so one commit):
   - `branch_reflog.empty_started_bases(repo, tips, targets)` replaces `empty_started_base`. Rule: the tip after the
     empty top run is dropped is an ANCESTOR of a target (not required to equal its tip). Result `EmptyStart`
     (`base` / not / `unknown`); one batched `tips_may_be_empty` read per call, `known_empty` walks only empty tips.
   - Consumers: creation guard (`branch_creation._empty_topped_refnames`), inventory (`_Pass.empty_start`, one batch
     per pass), sweep live check (`live_agent_work.unstarted`). Unknown: inventory UNCLASSIFIED, sweep holds, guard
     leaves the branch open.
   - Sweep: for this case the grace is `max(unstarted_grace_hours, JUST_STARTED_FLOOR)`, so the floor applies and the
     sweep agrees with the guard and the inventory. (Full grace everywhere; the floor is only a lower bound.)
   - Inventory: the empty-started branches join the pass's ONE batched reflog read (`_reflog_names`), which respects
     the budget (spent gives UNCLASSIFIED with `BUDGET_REASON`); the extra per-branch reflog process is gone. The
     empty-start gate read itself is outside the budget (like `common_dir`), because `test_zero_budget_...` requires a
     merged branch behind main to stay merged with no budget.
   - Tests in `test_branch_empty_top_protections.py`: main moves, young branch held by guard pools, inventory, sweep
     plan and apply; aged branch offered; injected `tips_may_be_empty` failure holds (inventory UNCLASSIFIED, not
     offered, not in MERGED); zero budget holds; the inventory reads the tips in one batch. The scratch probe
     (`untracked/scratch/review666`) is deleted. Failed first for the right reason (inventory read MERGED_DEFAULT).

## Verification

- Touched files: ruff, black, mypy clean (the two `tests/conftest.py` mypy errors are pre-existing, untouched).
- Wider targeted run (`tests/unit/core tests/unit/daemon -k "branch or unstarted or live or reflog or cleanup or preflight or creation or empty or owner or worktree or reap or inventory or park or proof or delete"`): 6409 passed,
  2 failed. Both failures were in `tests/unit/daemon/test_cli_worktree_reap_holder_proof.py` (asserted `is None` where
  the decision now answers a `CommitVerdict`; same cause as finding 2, introduced by the branch). Fixed with
  `assert_commits_refused` in a fifth commit; that file now passes (6 tests).

## Plan

PLAN.md Delivery & Milestones records slice 6. Nothing contradicted the model.
