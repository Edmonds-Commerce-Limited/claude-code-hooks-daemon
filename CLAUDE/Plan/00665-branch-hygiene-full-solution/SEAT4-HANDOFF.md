# Seat .4 handoff — Plan 00665 delete-proof rework and active-wip ledger

This is a restart handoff for the worker seat `claude-code-hooks-daemon.4`. Keep it current until v3.80.0 publishes. Private detail stays in the evidence store; this file stays neutral.

## Branches

| Branch                             | Role                                                                   | State                                                                  |
| ---------------------------------- | ---------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `fix/s2-create-undo-ssh-proof`     | the ONE hand-over branch for .2 (contains release tip `bb840f142`)     | pushed; worktree `untracked/worktrees/s2-g9`; route wiring in progress |
| `agent-a72d0f3f9c673d11f-df7f5e19` | ledger step 1 (store, CLI), reviewed three times                       | merged into the hand-over branch (`6a3fb462f`)                         |
| `agent-ae1334f5944d7e90e-2a17d65b` | ledger step 2 (pool count, preflight line, release add) at `805e2a8c2` | pushed; NOT yet merged into the hand-over branch                       |

Interim rule until v3.80.0 is installed: no typed remote branch delete unless the tip is proven an ancestor of `origin/main`. So the two `agent-*` branches stay on the remote until the release lands.

## Design in force (owner rulings 2026-12-14)

- **When a branch is deletable:** it is an ancestor of the remote default, OR of a holder. A holder is another remote branch whose live tip equals its tracking ref.
- **Shared decision function:** every route uses `core/branch_delete_decision.decide_deletions` with `standard_refusals(repo)`.
- **R1, checked-out branches:**
  - Default-proven and checked out in an idle, clean worktree: detach at the same commit, then delete.
  - Holder-proven and checked out anywhere: refuse.
  - Live or dirty: refuse.
- **R2, batch evaluation:** the whole batch is judged together. No candidate vouches for another; iterate until stable.
- **R3, never a candidate:** a branch that is protected, exempt, the default, an integration line, `release/*`, or in the active-wip ledger. `release/*` is protected by default.
- **Remote deletes:** the holder must be the default, an integration line or `release/*`.
- **Worktree removal:**
  - Only past-TTL scratch is deleted, and only the exact paths the verdict listed.
  - Removal never uses force, and always passes `-c status.showUntrackedFiles=all`.
  - Git's own refusal keeps the worktree.
- **Active-wip ledger:**
  - The ref `refs/hooks-daemon/active-wip` is shared, pushed, and written by compare-and-swap with a lease.
  - Any unreadable ledger state fails closed.
  - Ledgered branches count under `branches.wip.cap` only. There is no second limit.
- **Testing:** test once, together. Both shard lanes and the re-checks run only on the final merged tree. There is no per-unit CI.

## Units left (narrow, because builders exhaust their context after one or two routes)

01. `daemon/branch_safety.py` WIP (`bb8b40aa7`): make the daemon tests green.
02. `core/branch_handover.py` and `core/worktree_reaping.py`, plus `tests/unit/core/test_automatic_routes_owner_model.py`.
03. Typed routes: `daemon/cli.py` delete-branch and branch-sweep, `handlers/pre_tool_use/destructive_git.py`, `core/branch_removal_request.py` and `core/branch_reject_remote.py`. The M3 approval path also honours `standard_refusals`.
04. Remaining automatic routes:
    - `core/branch_cleanup.py`, including clearing the ledger entry when `release/<v>` merges;
    - `core/branch_sweep.py`, whose `pool_count` must include the ledger;
    - idle reaping and disposal.
05. Route-level tests in `tests/unit/core/test_delete_routes_owner_model.py`, including a ledgered branch that survives every route.
06. Merge `805e2a8c2` and write release note 161. Release notes 160 to 162 need renumbering by .2.
07. A code review of the whole rework.
08. Both shard lanes on the final tip, using `untracked/scratch/s-20261213T221121Z-437aabf5/run-shards.bash a|b` in s2-g9. Lane a runs in s2-c8, lane b in s2-accept, each in its own editable venv.
09. Fresh re-checks of automatic loss and of remote delete (M1 to M3), labelled (1), (2) or (3).
10. Hand over to .2.

The detailed handoff written by the builders is `untracked/scratch/261214-a3835e3d4b6a9cbef-handoff.md` in s2-g9.

## Evidence and follow-ups

- **Private evidence:** repo `untracked/coord-evidence`, branch `evidence/secreview-664-r5`, file `evidence/guard-probes-261212/corpus-00665/recheck-d1d3-cbf93fe45.md`. It holds the incident at 04:50Z, every re-check through the seventh, and the sub-agent guard evasion.
- **Niggles:** N989 (a quoted heredoc to teamchat is scanned by destructive_git) and N990 (an integration-line proof ignores a same-batch deletion). Both are in `00474-niggles-ledger-seventeen/NIGGLES.md`.
- **Issue #686:** known limits of the D1 gh judge, assigned to this seat.
- **Post-release follow-ups:**
  - O10 worktree-content rules on main;
  - the "contained elsewhere" remote proof tier still on main, reached by typed routes;
  - N990;
  - the WorktreeCreate undo, which still forces only after a plain remove fails on its own registration;
  - `/tmp` refusals of probe scratch, a niggle to file if they recur;
  - the agent-typed worktree-removal guard, which still judges against the wide regenerable list (class 3).
