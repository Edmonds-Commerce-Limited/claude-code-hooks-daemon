# Review r6: the r5 fixes

Delta: 776e03fae and f720ffa75 (the fixes for review r5, see [r5](261212-review-r5-2-3-prep.md)).

## Verdict: APPROVE

R1 to R4 and N1 to N3 of r5 are fixed. Four new findings, all taken on the same branch.

## Main-checkout resolution (as reviewed)

- A linked or sub-agent worktree resolves to the main checkout (`/workspace`).
- A bare clone, a separate git directory or a submodule falls back to the checkout itself.
- A missing main config means tree storage.
- An invalid `plan_workflow` block becomes a `PlansError`.

## New findings

1. Risk (`utils/git_repo.py`, `mkplan.bash`): the main checkout's working-tree config decides storage for the whole clone. A main checkout parked on a feature branch, or not yet pulled, keeps every worktree in tree mode, so plans land in the tree. Taken: the rule is in DESIGN.md, the post-merge item says to pull main first, and a SessionStart advisory (advisory only, two file reads, nothing on a PreToolUse path) fires when a worktree says hybrid and the main checkout says tree.
2. Nit (`daemon/cli.py`, `find-plan`): the plan directory came from the current worktree's config and the storage from the main checkout's. Taken: both come from `load_plans_meta`, and an invalid config prints `ERROR:` and exits 2.
3. Nit (`plans_meta.py`): `_manual_reason` repeated `_install_hook`'s hooks-path check, outside the lock. Taken: one `_hooks_directory` helper, and the reason is read inside the lock.
4. Nit: tests were missing for an invalid main config, a bare clone and a separate git directory, and for `find-plan` and the pre-push guard run from a linked worktree. Taken.

## Correction to the journal pre-check rationale

The reason not to pre-check a journal number before mounting is not that the highest number misses archived plans (it counts `Completed/`). It is that the local copy of `origin/plans` can be stale, so a pre-check would wrongly say "not found" for a plan another seat pushed since the last fetch. The comment in `mkplan.bash` now says this.
