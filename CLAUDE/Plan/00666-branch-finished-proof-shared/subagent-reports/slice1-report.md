# Slice 1 report: empty-tree discount in decide_deletions (Plan 00666 Tasks 1.1 part, 1.3, 2.1, 2.2, docstrings)

Worktree: /workspace/untracked/worktrees/branchproof-read, branch fix/802-branch-finished-proof.

## What changed

- `src/claude_code_hooks_daemon/core/branch_park.py`: new `EmptyTop(effective_tip, dropped)` and
  `empty_top_run(repo, tip, target, *, timeout)`. Built on `_walk_shape`, so every tree and parent is checked
  against the stored objects (no commit-graph). It walks the first-parent chain from the tip while the commit is
  in the empties set; merges and roots are never empties (inherited from `_walk_shape`). None on any git failure.
  The old uncalled `is_content_free` and `ParkWalk.is_content_free` are left in place (still uncalled).
- `src/claude_code_hooks_daemon/core/branch_delete_decision.py`:
  - `DeleteDecision` gains `effective_tip: str | None` and `empties_dropped: tuple[str, ...]` (newest first).
    Every decision made after the tip is read carries them (allowed, unproven, and the checkout/live/dirty
    refusals). `tip` stays the real tip; the lease/delete is on `tip`, never `effective_tip`.
  - `_decide_one`: if the real tip is not an ancestor of the default, `empty_top_run(tip, default_ref)` runs.
    When it drops anything, the default ancestry test is repeated on the effective tip, and the holder tier
    (both the real search and the wording search) and `_superseded` (and the batch-holder wording) judge the
    effective tip. Superseded therefore excludes the top empties from the cherry/patch-id commit set because
    `unique = rev-list --no-merges <effective tip> ^default`. An empty commit in the MIDDLE of unique work stays
    in that set (not discounted, as ruled).
  - Module docstring says so.
- Task 1.3: `tests/unit/daemon/test_branch_safety_survivor.py`
  `test_empty_commits_above_a_pushed_surviving_ref_are_unproven` rewritten to
  `..._are_remote_held` (tier remote-held, is_safe True, refusal None); the unused `TIER_UNPROVEN` import removed.
  The other tests in that file (real commit on top, no remote holder, empty merge) pin things still true and pass.
- Docstrings fixed: `src/claude_code_hooks_daemon/daemon/branch_safety.py` `patch_equivalent` (no more
  `empty-commits-only`) and `src/claude_code_hooks_daemon/core/remote_branch_proof.py` `_net_change_state`
  (no more "caller's empty-commit walk").

## Tests

New file `tests/unit/core/test_branch_delete_decision_empties.py` (17 cases, reuses `World`/`git`, `_hold`).
RED run before any src change: all failed, the substantive ones with "neither merged ... nor held" (the right
reason), the rest on the missing field. Cases: (a) 1 and 2 empties over merged work, LOCAL and REMOTE; (b) park
marker built with `branch_park._write_park_commit`; (c) park marker over work in a pushed integration line, holder
tier, LOCAL and REMOTE; (d) content commit on top, and content under an empty (refused, reports the empty dropped
and the content commit as effective tip); (e) `-s ours` empty merge commit and an orphan empty root commit never
discounted; (f) empties over unmerged work refused, and an empty in the middle of unique work proves nothing;
(g) cherry-picked plus empty on top -> superseded naming `origin/other`, both scopes; superseded unchanged without
the empty. GREEN: 17 pass.

Targeted run (test_branch_delete_decision\*, test_branch_safety\*, test_remote_branch_proof\*, test_branch_delete\*,
test_worktree_reap\*, test_branch_park\*, test_branch_cleanup\*): 735 passed. ruff, black, mypy clean on the touched
files. No full QA run.

## Task 2.2: why superseded is skipped for a checked-out branch (not lifted)

The condition is `name not in held_names` in `_decide_one` (branch_delete_decision.py, now around :615, was :590);
`held_names = checkouts if scope is Scope.LOCAL else {}`. `git blame` / `git log -S` put it in commit `dba944d4a`
("Branch delete: a branch whose work is patch-equivalent ... is removable", #628), whose message says "A checked-out
branch keeps the old rule". The old rule is the Q33 ruling, which `1a7f87877` and `d5d2dd75c` (2026-12-14) wrote
into the holder tier: a checked-out branch is proven only by the default or a pushed, declared integration line, and
never by an ordinary holder. The release note `UNRELEASED/release-notes/012-...` repeats it ("A branch checked out in
a worktree is still proven only by the default or a declared integration line"). No commit or plan I found gives a
reason tied to uncommitted or untracked work; the dirty/live/locked checks are separate and run after the proof
(`_decide_one` tail: `_tree_is_clean`, `live_check`). So the skip is a carried-over policy choice, not a data-safety
guard, and lifting it for the reap's own worktree looks consistent with the plan. Not changed here.

## Notes and risks for later slices

- Cost: `empty_top_run` walks `default..tip` (log plus one `cat-file --batch` of every commit in the range) for
  every tip that is not already an ancestor of the default. There is no cap; a very long unmerged branch pays it once
  per decision. A cheap pre-check (tip tree equals its first parent's tree) could skip it; not added.
- The walk target is `default_ref` only. An empty top run that sits above work held by a holder is dropped by that
  walk too, because those commits are not in the default's history.
- `proof_detail()` does not mention the dropped empties; callers should read `empties_dropped`/`effective_tip`.
- No contradiction with the plan's model found.
- Commits: see `git log` on the branch (tests+src+docstrings in small commits).
