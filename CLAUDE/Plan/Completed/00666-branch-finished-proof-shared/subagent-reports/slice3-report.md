# Slice 3 report: reap reasons, agreement matrix, release callout (Plan 00666 Tasks 1.1, 1.2, 2.3, 3.1)

Worktree: /workspace/untracked/worktrees/branchproof-read, branch fix/802-branch-finished-proof. Every commit is pushed.
Venv: `untracked/scratch/v313`. Targeted pytest, ruff, black, mypy only.

## Task 2.3: worktree-reap reasons from the decision (commit 29ba8b981)

- `core/branch_delete_decision.py`: `DeleteDecision` gains `remaining` (commits of the effective tip the default lacks,
  newest first), `held_by` (refs holding the work elsewhere, wording only) and `proof_blocked` (a proof exists, a keep rule
  refuses). A checked-out, unproven branch now runs the superseded search FOR WORDING ONLY (`_held_labels`); nothing it
  finds proves anything, Q33 is unchanged. Its refusal reads: "<b> is held elsewhere on <refs> but checked out here; only
  the default or a pushed, declared integration line may prove a checked-out branch (owner ruling Q33). Merge it into the
  default, or remove its worktree and then run delete-branch, which accepts patch-equivalent holders once it is not
  checked out". The ordinary-holder checked-out refusal also sets `held_by`. Refusals after a proof (main checkout,
  locked, live, not clean) go through `_blocked` (`proof_blocked=True`).
- The wording search passes `with_tags=False`: reading live tags is a second remote read, and
  `test_worktree_judging_one_live_read` pins one read per run. Consequence: a checked-out branch held ONLY by a tag is
  worded as "remaining" (still refused, as before).
- `core/worktree_reaping.py`: `CommitVerdict`, `describe_unproven`, `WorktreeState.commit_verdict`. `LandedFn` may now
  return `LandedProof | CommitVerdict | None`. `reap_problems` reports ONE problem from the verdict (held elsewhere text,
  or "N commit(s) remain on <b> that the default and every live holder lack: <short sha subject>; ... (and K more)",
  bounded at 5), and an empty verdict (proof blocked by a keep rule such as dirty) adds no commit problem, so a dirty
  worktree on a merged/empty-top branch is refused for its dirty paths only. Counts remain the fallback when no decision
  was read. Dirty refusal, reflog rule (#677), base-unread and the #861 scratch verdict are untouched.
- Route check (the brief asked to verify): `test_the_named_route_for_a_held_elsewhere_branch_is_true` removes the
  worktree and then the decision allows the branch with proof `superseded`. True.
- Tests: `tests/unit/core/test_worktree_reap_commit_verdict.py` (6).

## Task 1.1 and 1.2: agreement matrix (commit 962a2a28e)

`tests/unit/core/test_branch_finished_matrix.py`: 6 cases (empty commit; park marker; park marker on work in a pushed
declared line; cherry-picked; merge commit contained; real unique commit), each run unchecked (decision, reject, preflight)
and checked out in a clean worktree (reap added). Plus a test that the checked-out cherry-picked refusal names Q33,
`origin/other` and `delete-branch`. 13 pass. Guard tests (1.2): unique commit refused everywhere, dirty-on-empty-topped
and dirty-on-unique reap tests.

Real defect found and fixed: `branch_removal_request.file_removal` called `classify_branch` with `remote_listing=None`,
so a branch held by a declared line or by patch-equivalents was "unproven" and FILED for a vote (and its commits listed),
while the delete decision called it deletable. It now passes `LazyRemoteRefs(repo, branches.remote)`. A checked-out
held-elsewhere branch is still filed (Q33: the vote is its one route).

Weakest-consistent statements, deliberately:

- Preflight is offline: held elsewhere is asserted only as "not MERGED" (pool OPEN).
- `compute_inventory` measures against the default only (DESIGN.md section 2), so for the line-held and cherry-picked
  cases it still lists the commits (never filed). Marked `inventory_empty=False` in the matrix.
- Checked-out cherry-picked: reject files a request (kept everywhere, Q33), asserted as such.

## Coordinator additions

A) `tests/unit/core/test_branch_empty_top_protections.py`:

- Ledgered (active-wip) branch whose only commit is `--allow-empty`: not offered by the sweep, not deleted. PASSES.
- **CONTRADICTION / REGRESSION, not fixed**: a young branch with only an `--allow-empty` first commit and no ledger entry
  IS offered ("would delete fresh (proven merged into main)") and is in the MERGED pool. Cause: the unstarted grace
  (`branch_reflog.judge_unstarted`, via `made_commits`, used by `branch_inventory._unstarted_verdict`,
  `live_agent_work.default_sources.unstarted` and the creation guard) treats the reflog `commit:` entry of the empty commit
  as work, and `_unstarted_verdict` also requires the REAL tip to sit at a target tip. Before slice 2 such a branch was
  OPEN. Pinned as `xfail(strict=True)`. Fix needs a decision: make the three consumers judge the effective tip (after
  `empty_top_run`) and ignore commit entries when every commit of the branch is empty. I did not do this (three modules,
  beyond this slice's brief); the live-process check still protects a branch an agent has a cwd in. The decision itself
  cannot "not offer" it: it is merged by the ruled model; protection lives in the callers' live checks.
  B) Park marker over REAL unmerged work: PARKED pool (not MERGED, not OPEN), `parked.cap` still refuses ("Parked branches:
  2 (cap 1"), `park_branch(clear=True)` still works. All pass; nothing broken.

## Task 3.1

`CLAUDE/UPGRADES/UNRELEASED/release-notes/007-branch-tools-give-one-verdict-empty-tops-hold-nothing.md`. States all points
in the brief plus the file_removal live read, the removed park-carried state and the v7 cache, and the ledger protection of
`--allow-empty` branches (not the young-unledgered case, see A). No truth-changes or config-changes entry: no live doc or
config names `park-carried` (only Completed plan history and CHANGELOG).

## Verification

Targeted: worktree\*/branch_delete\*/branch_reject\*/removal\*/daemon branch_safety+cli_delete_branch (1635 passed), removal
request and daemon branch tests (1045 passed), the new modules. ruff, black, mypy clean on touched files. PLAN.md: Tasks
1.1, 1.2, 2.3, 3.1 ticked. Tasks 1.3 (done in slice 1) and 2.2 (Q33 kept, not lifted) left as they were.
