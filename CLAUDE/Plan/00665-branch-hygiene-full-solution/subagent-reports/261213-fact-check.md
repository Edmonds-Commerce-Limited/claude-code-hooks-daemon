# Fact check: PLAN.md and GAPS.md (Plan 00665)

Checked against the worktree (main 0cae2db25 = origin/main). Summary: 1 REFUTED, rest VERIFIED, 3 UNVERIFIABLE.

## REFUTED

1. GAPS A14 cites `e7646462d, PR #569` as the stale-tracking fixes. `e7646462d` is "Merge pull request #496", a different PR. #569 is merge `65f84e99d`. The stale-tracking commit is `840404577` ("Remote delete: name a stale tracking default in the unmerged denial"), and `1e6b977cc` also touches it. Fix the citation.

## Citations (VERIFIED unless noted)

| Claim                                                 | Verdict  | Evidence                                                                                                                                                                                                                                                                                                                                       |
| ----------------------------------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| destructive_git.py:3341-3391 remote delete allow path | VERIFIED | `_remote_delete_note` called at 3341; returns ALLOW when no verdicts remain (3390)                                                                                                                                                                                                                                                             |
| remote_branch_proof.py:1185                           | VERIFIED | `def prove_remote_merged` at 1185. Live `git ls-remote` batched per chunk (lines 36, 923)                                                                                                                                                                                                                                                      |
| branch_hygiene_runner.py:124-151                      | VERIFIED | `sweep_handed_over` 124-151 calls `remove_handed_over`                                                                                                                                                                                                                                                                                         |
| branch_handover.py deletes remote and local           | VERIFIED | `remove_handed_over` docstring: remote copy, worktree, local branch; lease on proven tip                                                                                                                                                                                                                                                       |
| No merged-delete path creates a backup or archive ref | VERIFIED | `delete_remote_branches` (branch_cleanup.py:1663) uses `push_leased_deletes` and prints a `git push <remote> <sha>:refs/heads/<name>` text line. No `update-ref` in handover, runner or proof. `refs/archive/*` is only read as a holder. Caveat: branch_practice.py:29 advisory still suggests creating `refs/archive/<name>` (covered by G1) |
| branch_reject_remote.py:255-265, 522 no-PR route      | VERIFIED | `retire_pr` returns None when no PR carries the tip. Line 522 `retire=subject.pr_number is None`. Module docstring line 1 and cli.py:15716/15750/8222 still say "closed unmerged"                                                                                                                                                              |
| branch_park.py push paths                             | VERIFIED | `_park_remote_only` 1017-1050 always pushes. 1172-1182 pushes when `push` is true                                                                                                                                                                                                                                                              |
| daemon/cli.py:7840-7846                               | VERIFIED | `push = branches.park.push if args.push is None else args.push`, `remote=branches.remote`                                                                                                                                                                                                                                                      |
| park ignores `branch.<name>.pushRemote`               | VERIFIED | case-insensitive grep for pushremote and push_remote in branch_park.py and cli.py: no hits                                                                                                                                                                                                                                                     |
| worktree_reaping.py:745-755 reflog check              | VERIFIED | `reflog_unheld=unheld_reflog_commit(...)` at 750-754                                                                                                                                                                                                                                                                                           |

## Statuses

- Fixed fef2cdc23 (A5): on main (ancestor of origin/main). Subject "Plan 00637: coordinator no-value retire". VERIFIED.
- Fixed c0363a965 / #678 (B1): on main. VERIFIED.
- #680 (B3): `fe3ef3778` on main. VERIFIED.
- #673 (B4): `de51b4fb7` on main. VERIFIED.
- #664 (B13): `bb211cc38` on main. VERIFIED.
- #639 (`673b7b4bb`) and #663 (`034d80772`) (F3): on main. VERIFIED.
- Held 53aea4bd4 (B2) and 5337513bf (C5): not ancestors of main. VERIFIED.
- "#677, #679, #651, #240 still open": UNVERIFIABLE offline (needs `gh issue view`).
- Reviewer findings on 53aea4bd4 (B2): UNVERIFIABLE here (not read).
- Issue/ledger numbers (#605, N680, ...): UNVERIFIABLE here. `subagent-reports/261213-inventory-sources.md` exists.

## A8 premise

`git ls-remote --heads origin guard-certain-roots` returns 24c71a0d..., so the branch exists on the remote now. VERIFIED.

## Acceptance testability

- A1: testable (bare-remote fixture).
- A2: testable. It needs a before/after `git for-each-ref` comparison to assert "no backup ref anywhere".
- A3: "removed or handed over" is vague. Name the accepted end states, or the test cannot fail.
- A4: testable. "Past its maximum age is surfaced once" needs a clock seam.
- A5: a measured week, not a test. It has no pass threshold beyond "no warning" and needs a named client project.
- A6: three claims in one line. Split them.
- A7: "each refusal" is an open set. Enumerate the refusals, or the line is untestable as written.
- A8: not a suite test. It can only be checked after the release merges, and then by a live GitHub 404.
