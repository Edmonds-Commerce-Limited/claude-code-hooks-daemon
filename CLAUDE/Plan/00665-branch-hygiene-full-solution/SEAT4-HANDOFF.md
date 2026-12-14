# Seat .4 handoff — Plan 00665 delete-proof rework and active-wip ledger

This is a restart handoff for the worker seat `claude-code-hooks-daemon.4`. Keep it current until v3.80.0 publishes. Private detail stays in the evidence store; this file stays neutral.

## Branches

| Branch                                  | Role                                                                   | State                                                         |
| --------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------- |
| `fix/s2-create-undo-ssh-proof`          | the ONE hand-over branch for .2 (contains release tip `bb840f142`)     | pushed; worktree `untracked/worktrees/s2-g9`                  |
| `agent-a72d0f3f9c673d11f-df7f5e19`      | ledger step 1 (store, CLI), reviewed three times                       | merged into the hand-over branch (`6a3fb462f`)                |
| `agent-ae1334f5944d7e90e-2a17d65b`      | ledger step 2 (pool count, preflight line, release add) at `805e2a8c2` | merged into the hand-over branch                              |
| `refs/hooks-daemon/handover/guard-unit` | .2's secret-guard unit `73cdbe189`, not a branch                       | merged as `cbcd42093`; the ref stays until v3.80.0 is on main |

Interim rule until v3.80.0 is installed: no typed remote branch delete unless the tip is proven an ancestor of `origin/main`. So the two `agent-*` branches and the guard-unit ref stay on the remote until the release lands.

## Design in force (owner and coordinator rulings 2026-12-14, after audit pass 1)

- **Merged means ancestry only.** Squash merges are banned outright; squash-merged or patch-equivalent branches are never treated as merged.
- **When a branch is deletable:** it is an ancestor of the remote default, OR of a holder. A holder is another remote branch whose live tip (`ls-remote`) equals its tracking ref. Typed routes always use the live tip.
- **No remote at all:** only when `git remote` is empty, the local default proves, if it resolves unambiguously and is never the candidate. A remote with a missing tracking ref refuses.
- **One decision, one executor:** every route uses `core/branch_delete_decision.decide_deletions` with `standard_refusals(repo)`, and deletes through `core/branch_delete_exec.py` (a conditional ref delete on the proven commit, or a leased push), so a moved tip keeps the branch. `tests/unit/core/test_branch_delete_call_sites.py` enforces this.
- **R1, checked-out branches:**
  - Default-proven and checked out in an idle, clean worktree: detach at the same commit, re-verify, then delete.
  - Holder-proven and checked out anywhere: refuse.
  - Live or dirty: refuse.
- **R2, batch evaluation:** the whole batch is judged together. No candidate vouches for another; iterate until stable.
- **R3, never a candidate:** protected, exempt, the default, an UNMERGED integration line or `release/*`, or a ledgered branch. Merged release and integration lines are deletable.
- **Remote deletes:** the holder must be the default, an integration line or `release/*`.
- **Worktree removal:**
  - Deletes only past-TTL scratch, plus the regenerable top-level dirs (`.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `build`, `dist`) when the branch is default-proven, the worktree is not live, and the scan finds no nested repo, `.git` file, symlink or mount inside. Only the exact paths, each re-checked.
  - Removal never uses force, and always passes `-c status.showUntrackedFiles=all`. Git's own refusal keeps the worktree.
- **Active-wip ledger:**
  - The ref `refs/hooks-daemon/active-wip` is shared, pushed, and written by compare-and-swap with a lease. Any unreadable state fails closed.
  - Ledgered branches count once under `branches.wip.cap` only, and are never cleaned up.
  - Entries clear on merge into the default by every route and at release publish. The preflight lists stale entries and every other ref under `refs/hooks-daemon/`.
- **Guards:** the squash-merge guard only blocks (no warn mode, no disable line in its refusal). A commit on a detached HEAD is refused outside a rebase, cherry-pick, revert, bisect or merge. Detached checkouts are for read-only use.
- **Secret guard stdin rule:** stdin to any shell, ssh or interpreter is judged by default; only the five reviewer-passed data shapes are let through.
- **Testing:** .2 runs the one shard set on the hand-over SHA. This seat's re-checks and the coordinator's audit pass 2 run on the same SHA. Builders run only the tests for what they edit.

## Units left

1. The whole-tree code review on `d4b81c30a`, in two parts (delete routes; ledger, gate, guards and release notes), then a delta review of the later commits.
2. The secret-guard `many_link_directories` case: build to the rule .2's reviewer gives for an unplaceable remote `cd` followed by a relative name.
3. The reviewer's check of the allowlist commit `203db1de0`.
4. Fix whatever the reviews find, then hand over to .2 (target about 16:30Z, outer limit 17:00Z).
5. After hand-over: fresh re-checks of automatic loss and of remote delete (M1 to M3) on the hand-over SHA.

The detailed builder handoff is `untracked/scratch/261214-a3835e3d4b6a9cbef-handoff.md` in s2-g9. The audit report is `untracked/scratch/audit-pass1.md` there.

## Evidence and follow-ups

- **Private evidence:** repo `untracked/coord-evidence`, branch `evidence/secreview-664-r5`, file `evidence/guard-probes-261212/corpus-00665/recheck-d1d3-cbf93fe45.md`. It holds the incident at 04:50Z, every re-check through the seventh, and the sub-agent guard evasion.
- **Niggles:** N989 (a quoted heredoc to teamchat is scanned as a command by several guards) and N990 (an integration-line proof ignores a same-batch deletion). Both are in `00474-niggles-ledger-seventeen/NIGGLES.md`.
- **Issue #686:** known limits of the D1 gh judge, assigned to this seat.
- **Post-release follow-ups:**
  - the secret guard's value-taking interpreter and ssh flags (to be filed as an issue);
  - keep-notes and ledger-history pruning;
  - O10 worktree-content rules on main;
  - N990;
  - the WorktreeCreate undo, which still forces only after a plain remove fails on its own registration;
  - the agent-typed worktree-removal guard, which still judges against the wide regenerable list (class 3).
