# Slice 5 report: failure classification and review fixes

Venv: `untracked/scratch/v313`. Targeted pytest, ruff, black, mypy only. Base checkout `f985b0c7e` was a throwaway
detached worktree, removed with plain `git worktree remove`.

## Part 1: the failures slice 4 called pre-existing

Slice 4 compared against the slice-3 head, which is on this branch, so "also fails there" did not show they were old.
Run on the origin/main base `f985b0c7e` (two runs, same venv, PYTHONPATH at that checkout):

- `test_automatic_routes_owner_model.py` and `test_delete_routes_owner_model.py` (61 tests): 61 passed twice on base.
  On the branch head 15 failed, identically across two runs (not flaky).
- `test_live_default_rewound.py` (18 tests): passed on base; 2 failed on the branch.
- All 17 are INTRODUCED by this branch. None is pre-existing, none is flaky.

Two causes, both in tests (the product behaviour is the intended model):

1. The owner-model `_commit` helpers built "work" with `commit-tree` on the parent's own tree, i.e. empty-tree
   commits, which the empty-top model correctly treats as holding nothing. Fixed: both helpers now build a content
   tree with `tests.support.git_fixtures.content_tree`.
2. Tests asserting `landed_proof_fn(...)(name) is None` now get a `CommitVerdict` (the decision's words, slices 1-3).
   They now assert the answer is not a `LandedProof` (3 tests in two files).

Result of a wider targeted run (`tests/unit/core -k "branch or unstarted or live or reflog or cleanup or preflight or creation or empty or owner or worktree or reap"`): 4931 passed, 2 failed (the two rewound-default tests, fixed after).

## Part 2: review findings (all fixed, one commit each, all pushed)

1. `_held_labels` wording search moved to a second pass (`labelling`) that runs after every verdict and only while
   time is left. Test: a slow wording search (fake clock) does not make a later branch's superseded proof time out.
   Not run red against the old code (the source-tree guard refuses an overlay checkout).
2. Preflight: `branch_park.tips_may_be_empty` reads all tips and parents in two batched reads; `empty_top_run` takes
   `known_empty` so only empty tips are walked per target. Test: read count stays 2 for 6 refs.
3. `CommitVerdict` carries `tip`; `WorktreeState.verdict_in_force()` honours a reason-less (keep-rule) verdict only
   when it equals `state.tip` (a missing tip never matches). Three tests (match, other tip, no tip). The
   `proof_change` re-read still has no proof object to compare for a blocked verdict; the tip binding is the
   stand-in.
4. Removed `is_park_residue`, `ParkWalk.is_residue`, `is_content_free` and `ParkWalk.is_content_free`; no tests
   referenced them (only two old release notes mention `is_park_residue`, left as history).
5. Checked-out ordinary-holder refusal now uses `_checked_out_wording` (held elsewhere plus route); two existing
   assertions updated. `describe_unproven` no longer claims "every live holder lack"; it says the decision found them
   on neither the default nor a live holder. `patch_equivalent` excuses only the empty top run (new test file
   `tests/unit/daemon/test_branch_safety_patch_equivalent.py`). `tmp_commit` docstring fixed; the duplicate
   `_work_commit` replaced by the existing `commit_content` in `git_fixtures`.

Note: the matrix case for a checked-out ancestry-holder was covered by the two updated assertions in
`test_branch_delete_decision.py`; I did not add a case to the four-tool agreement matrix itself.

PLAN.md: Delivery & Milestones now records Task 3.2 progress (PR #894 opened, review done). The checkbox stays open
(PR CI and merge after the v3.80.6 freeze remain). Nothing contradicted the model in PLAN.md.

Final head: `d998443f4`, pushed to origin `fix/802-branch-finished-proof`. ruff, black, mypy clean on touched files.
