# Re-check 1 "no automatic loss": live holders on every removal route (6062de262..ff1950d24)

Independent code-reviewer reports on branch `fix/s2-create-undo-ssh-proof`. The verdicts are the reviewers'; builder notes are marked as such.

## Pass A: the delta on 6e22feec0 (verdict FAIL, finding G1)

- **The record-prune gap is closed (PASS).**
  - `core/worktree_side.py:1091-1100` passes the stale tracking refs (`stale_tracking_refs` with `LiveReads`) to the single `rev-list` as non-holders.
  - A failed listing spares every record that holds commits.
  - An unread remote leaves all of its refs stale.
  - Every edge case fails safe: `*/HEAD` refs, remote names containing `/`, glob characters in ref names, and an argument-list overflow.
- **Time budget (PASS, safe).**
  - With six or more remotes, the live read can overrun the hook's slot.
  - The next budget check then aborts before any lock is placed, so nothing is pruned.
  - Latency was noted as N1.
- **Import (PASS).** There is no import cycle; the first call costs about 0.12 s.
- **Tests (PASS).** 52 passed.
- **G1 (GO-BLOCKING, found by the wider sweep).**
  - The scratch sweep took a clone of another repository as held when the clone's own tracking refs contained each tip.
  - Those refs are never checked against the live remote, and scratch is deleted without an archive.
- **Not blocking:**
  - N1: the live read is budgeted for one remote.
  - N2: the scratch release counted stale refs (later fixed as S2).
  - N3: no prune-level unreadable-remote test (later added in ff1950d24).

## Coordinator rulings acted on

- **G1:** keep and report any foreign clone that holds a tip. The live-read alternative is filed as #713.
- **T3:** fix the typed worktree-removal proof tonight.
- **S2:** use the same live read in the scratch release.
- **Untracked files under the scratch TTL contract (N880):** accepted as existing design.

## Pass B: the range 6062de262..ff1950d24 (verdict PASS, no GO-BLOCKING finding)

### 1. Each fix, its unreadable paths and its tests

- **Prune, 6e22feec0** (`worktree_side.py:1090-1100`).
  - The exclusion comes before the `--glob=refs/*`.
  - A failed listing spares the record, and an unread remote means every one of its refs is stale.
- **G1, 0857fbccd** (`scratch_repos.py:1140-1144`).
  - Any foreign clone that holds tips is protected, and the report names the clone and its tips.
  - The helper that read the clone's own refs is deleted.
- **S2, 9520c3b28** (`scratch_worktree_release.py:174-246`).
  - Stale refs are excluded from the HEAD holder check and from the reflog rev-list.
  - A failed listing holds the worktree.
- **T3, 02e896c0a** (`destructive_git.py:944-959, 1069-1090`).
  - Stale refs are excluded per namespace.
  - A failed listing raises `_Unverifiable`, which denies.
- Each fix has a test that fails without it.

### 2. G1 and S2

- `ProjectGit.verified` holds only refs the live `ls-remote` confirmed. Other remotes, `origin/HEAD` and any failed read all count as stale, which keeps the worktree: the safe direction.
- A PROTECTED verdict is surfaced as the filing hint (`scratch_sweep.py:1184`, `scratch_filing.py:126`). It comes from the cached sweep inventory, so it is reported once per sweep and never per hook.

### 3. T3

- The live read runs inside the judge's `git_deadline` (`destructive_git.py:1100`, `git_repo.py:430-437`).
- A timeout makes every ref of that remote stale, so the command is denied.
- If the budget is already spent, `ContainmentUnknown` is raised, which also denies. No path allows.
- The deny names the tag alternative.
- With mode `off`, worktree removals are not judged at all, so nothing changes.

### 4. Whole-tree sweep: no GAP

- **LIVE-GATED:**
  - the worktree_side prune and `unique_commit_reason`;
  - scratch_worktree_release (S2);
  - destructive_git typed removal (T3);
  - merged_worktree_disposal;
  - active_wip ledger clear;
  - branch_reject's remote route;
  - branch_delete_decision.
- **PRE-FILTER, followed by a live decision before any removal:**
  - `unheld_reflog_commit` in idle_agent_worktrees and worktree_reaping;
  - worktree_remove_handler's `--contains HEAD`;
  - the reaper's `branch --merged`;
  - branch_safety's evidence;
  - branch_cleanup `default_targets`;
  - branch_handover `_Containment`.
- **LOCAL-ONLY:**
  - branch_reject's local route (the default resolves to `refs/heads`);
  - ref_rewrite.
- **Adds refusals only:** branch_records.
- **NOT-A-DELETE-PATH:**
  - branch_park, branch_creation, git_sync, default_branch_landing;
  - other_remotes, reland_detection, worktree_judging, branch_block, ephemeral_branches, stale_checkouts, stale_litter, hygiene_runner.
- **branch_keep:** `completion_ended` can lift a keep on a stale tracking default, but any removal still needs a new vote.

### 5. Tests

The six named files: 164 passed.

### Not blocking (proposed as issues)

1. The deny wording still says no remote-tracking ref holds the work when a ref is only stale or its remote was unread (`destructive_git.py:1124-1127`).
2. No test covers T3's refusal when the tracking refs can't be listed (`:956-957`).
3. The stale-ref computation is duplicated in `scratch_worktree_release` and `worktree_side`.
4. The G1 reason can list up to 200 full commit IDs. It should show a few plus a count.
5. S2's `verified` map is read once per sweep and reused at release time.
   - Builder note: the record left behind goes through the live prune (6e22feec0), which checks live at release time and spares a record whose commit only a stale ref holds. The files deleted are a clean, detached tree, so nothing is lost.
6. branch_keep can end a keep early on a stale tracking default.
7. T3 adds one live `ls-remote` per remote to the PreToolUse judgement, bounded by the judge's deadline.

## Builder regressions

- At 6e22feec0, the removal and prune caller files: 2579 passed, 2 skipped.
- At ff1950d24, 159 files (every destructive_git, scratch and force-removal test, plus every removal and prune caller): 5434 passed, 3 skipped, 0 failed.
