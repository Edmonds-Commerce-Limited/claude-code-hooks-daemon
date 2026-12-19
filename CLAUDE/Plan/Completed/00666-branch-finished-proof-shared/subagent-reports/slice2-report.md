# Slice 2 report: preflight, inventory, branch-reject list, reap check (Plan 00666 Tasks 2.4, 2.5, 2.1 mark)

Worktree: /workspace/untracked/worktrees/branchproof-read, branch fix/802-branch-finished-proof. Every commit is pushed.

## What changed

1. Cost pre-check (`src/claude_code_hooks_daemon/core/branch_park.py`): `_tip_may_be_empty` reads the tip's stored
   commit and its single parent's stored commit (two `cat-file --batch` reads, no commit-graph). `empty_top_run` walks
   `target..tip` only when the tip tree equals its single parent's tree; a content, merge or root tip answers
   `EmptyTop(tip, ())` with no walk. A failed read is None (fail closed). New `walk_range` / `RangeWalk` (commits, merges,
   top run) share `_top_run` with `empty_top_run`. Tests: `tests/unit/core/test_branch_park_empty_top.py` (spy on
   `_walk_shape`: content, merge and root tips do not walk; an empty tip walks and drops the run). Commit 9eadf3fa9.
2. Task 2.4 (`core/branch_reject.py` `compute_inventory`): the cherry `+` list drops `empty_top_run(...).dropped`
   against the same base; merges stay listed; cherry `-` commits stay dropped. Tests in `test_branch_reject.py`
   `TestInventory` (park marker over a unique commit lists only it; empties over a unique commit; an empties-only
   branch lists nothing; a content commit above an empty one is listed) and `test_branch_removal_request.py`
   (an empty-only or park-only top over merged work raises `RemovalNotFiled` "proven" and files nothing, through
   `file_removal`; a park marker over unique work files one request whose inventory is exactly the unique commit).
   Commit 249eec223.
3. Task 2.5, one predicate everywhere (commit 01f19f12c):
   - `core/branch_creation.py`: `_carried_refnames` is replaced by `_empty_topped_refnames`: an unmerged work ref whose
     `empty_top_run(tip, target)` drops something and whose effective tip is an ancestor of a default target (remote
     tracking or local) or a pushed integration line is added to the `merged` set. It still runs offline (no ls-remote).
     No park trailer pre-filter any more; the cheap tip pre-check bounds the cost (two object reads per unmerged ref).
   - `core/branch_inventory.py`: `_pair_facts` uses `walk_range`; `ahead` and `unique` set aside the top empty run (not
     every park anywhere), so `ahead == 0` means "effective tip is in the target". `BranchState.PARK_CARRIED` and the
     `parks` fact are deleted; such a branch is MERGED_DEFAULT (or MERGED_LINE). `pool_for_ref(merged, parked)` loses
     `park_carried`. Pair-facts cache `_CACHE_VERSION` 6 to 7 (old entries counted parks only).
   - `core/branch_sweep.py`: the "park-carried" group and report section are gone; the branch reports as `merged`.
   - `core/branch_park.py`: `park_marked_refs` and its format constant had no caller left and are deleted.
     `walk_park_range` / `is_park_residue` stay (branch-park's `--superseded-by` gate, `patch_equivalent` evidence).
   - Docstrings in `branch_cleanup.py`, `branch_ladder.py`, `branch_stacks.py` no longer name park-carried.
   - Fix line check: a merged-pool branch gets the `branch-sweep --clean` / `delete-branch` lines; the new test
     `test_branch_creation_empty_top.py` runs the real `clean_sweep` after the preflight prints its line and both
     the park-marker and the `--allow-empty` branch are deleted, so the printed route is one the decision accepts.
     `test_branch_squash_era_states_gone.py` park-carried cases now assert MERGED pool, group `merged`, and that
     `clean_sweep` deletes it.
   - New preflight tests (`test_branch_creation_empty_top.py`): park marker over merged work is MERGED and not OPEN;
     1 and 3 generic empty commits likewise; a content commit over merged work stays OPEN; empties over unmerged
     work stay OPEN; an empty commit below a content commit does not hold it.
4. Reap integration (no reap code change): `tests/unit/core/test_worktree_reap_empty_top.py`, through
   `collect_worktree_states` plus `reap_problems` on a real clone and a clean linked worktree under
   `untracked/worktrees/`: a merged branch with a park marker on top (`commits_ahead_of_base == 1`,
   `landed_at_tip()` true, no problems), the same with a plain `--allow-empty` commit, and a content commit above
   merged work still produces a problem. It is reapable because `landed_proof_fn` goes through `decide_deletions`,
   which slice 1 taught to drop the top empties. The checked-out superseded rule is untouched.
5. PLAN.md: Tasks 2.1, 2.4, 2.5 marked done.

## Fixture fallout (real, and deliberate)

An empty-tree commit now counts as nothing everywhere, but ~25 existing tests used tree-identical `commit-tree` or
`--allow-empty` commits as stand-ins for "open work". They are now real file commits: new
`tests/support/git_fixtures.content_tree(root, base_tree)`, `tests/support/ladder_repo.add_open_branches`, and a
`_work_commit` helper in `test_branch_handover.py`, `test_branch_creation_line_merged.py`,
`test_branch_park_malformed.py`, `test_branch_stop_gate_live_agent.py`, `test_branch_stop_guard.py`; plus
`content_tree` use in creation, handover, hygiene fix lines, ladder, stop gate (4 files) and stop guard
(2 files). Two assertions changed meaning: `test_branch_inventory.py` (parked-merged is MERGED_DEFAULT; the
unreadable-walk test patches `walk_range`) and `test_branch_sweep.py` (a patch-equivalent record stands in for the
old park-carried one).

## Verification

Targeted run: all `tests/unit/core/test_branch_*.py`, `test_worktree*.py`, `test_removal*.py`,
`tests/unit/daemon/test_branch*.py`, `test_cli_delete_branch*.py`: 3364 passed, 2 skipped (xdist -n 8). Plus the three
new files and the reap test. ruff, black and mypy clean on the touched files. One pre-existing mypy error is reported by
`mypy src/.../core` at `core/branch_cleanup.py:162` (tuple assignment); I did not touch that code. No full QA.

Environment note: `/workspace/.venv` is broken here (its python symlinks to a 3.13 interpreter while its packages are
3.11), so I built a throwaway venv at `untracked/scratch/v313` (python 3.13, `uv pip install -e ".[dev]"`, xdist).

## Notes and risks for the coordinator

- Behaviour change worth a release-note line (Task 3.1): a branch with only an empty-tree commit above a target tip,
  including a young agent branch whose first commit is `--allow-empty`, now reads as merged in preflight and the sweep.
  The clean sweep's live-agent / young checks (`default_live_check`) still protect branches an agent is working in.
- The creation guard now walks ref tips of every unmerged work ref (two cat-file reads each, a walk only for an
  empty tip). Fine at current caps; a batched read of all tips would be the next step if a repository holds hundreds.
- `_empty_topped_refnames` tests each target (remote default, local default, pushed lines) separately; a branch merged
  only into the LOCAL default is MERGED here, as before for plain ancestry (issue (c), a target-set decision, untouched).
- No contradiction with the ruled model found.
