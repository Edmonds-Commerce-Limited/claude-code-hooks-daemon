# Plan 00671 design note: resumable branch proofs

Task 1.3, amended for Task 1.4. The first version (ccaaf607f) was reviewed read-only by
seat .2 on Opus for data loss. Its three severe findings, its scratch finding and its
conditions are folded in below, and the coordinator ruled the invariant. The facts this
note rests on are in `subagent-reports/proof-and-scratch-state.md` (file:line for each).
.2's second read (at e5e346e92) found no new data-loss issue and five exactness fixes to
section 7, folded in. The coordinator then approved the design to code (2026-12-22), with
.2 checking the final reader list in code review.

## The invariant

**A saved record may save time or cause a refusal. It may never by itself allow a
delete.**

Every positive answer that a delete rests on is re-checked live, under the live
admission filter, in the run that deletes. A record that is stale, corrupt, forged,
written by an older algorithm or read in the wrong scope can therefore cost re-work or
keep a branch, but cannot lose one. Every rule below follows from this, and the
differential test in section 8 tests it.

## What is wrong now

- `decide_deletions` gives a whole batch one deadline
  (`core/branch_delete_decision.py:519`). `_ProofBudget` (`:1029`) only records time
  spent; it never divides it. Branches are judged in sorted name order (`:486`), so the
  names at the end are starved.
- The expensive step is walking the holders in `_search_holders` (`:1386-1408`). There
  are up to 100 holders, each costing `git cherry`, a merges `rev-list` and an inexact
  `diff-tree | patch-id` pass.
- Nothing is saved between runs. A re-run meets the same limit at the same place, and a
  branch alone can still run out (#806: a plain "not merged" answer found only after the
  whole budget).

## 1. The unit of saved work is one holder check

A holder check asks which of branch B's unique commits holder H, at tip T, carries.
The check's answer is recorded as **the set of commits it covers, never "all"**. The
unique set is relative to the default's tip (`rev-list <tip> ^<default>`, `:1354-1355`),
so it is recomputed live on every run. A run then:

1. Recomputes B's unique set live.
2. Reads the records. A holder whose recorded covered set, intersected with the live
   unique set, covers every unique commit is a **hint**: it is checked first.
3. Runs the holder checks that have no record, newest first, recording each result.
4. Before a delete, re-runs live every deciding holder's check (usually one to three,
   a few seconds), under the live admission filter (section 3).

A run can only add records. So a large batch is finished across runs, and no holder
check is repeated unless its key changed.

## 2. Plain "not merged" first

Before any holder walk, a refusal-only check: if some unique commit of B changes a
path that no holder's history ever touched, no holder can hold a patch-equivalent of
that commit, and B is refused as "not merged: <commit> changes <path>, which no
holder's history touches". A wrong answer here can only keep a branch, never delete
one. It is a sound proof only under these conditions (review item 5):

- Paths come from `git diff-tree -r --no-renames` of each **non-merge** unique commit:
  both sides of a rename, and mode-only changes included.
- The holder query uses `--full-history`: `git rev-list -1 --full-history <holder tips> -- <path>`. Default history simplification hides a side-branch commit behind a
  TREESAME merge, and a local holder that contains the commit by identity would be
  missed.
- The holder set is a **superset** of the proof's: the default, tags (for a local
  delete), and every admitted candidate.
- It is skipped when the unique set is merges only (the #806 rebuilt case) or when a
  commit changes no path (an empty commit).

A squash or combined commit does not change the answer: a squash is not
patch-equivalent to its parts under `git cherry` or a verbatim patch-id either. A
plain-no result is recorded with the scope in its key, like every other record.

## 3. What makes a holder admissible, re-checked live before any delete

Today a holder counts only if all of these hold (review item 3). The live re-check
before a delete applies all of them again, whatever a record says:

- Its tracking ref equals its **live** `ls-remote` tip (`:1364`). A holder force-pushed
  or deleted on the server fails this, even when the local ref still matches a record.
- It is not the branch itself and not any name in this removal pass (`:1362`): no
  circular proof.
- It is within the first 100 candidates (`MAX_SUPERSEDED_HOLDERS`, `:1019`).
- For a remote delete, it is a branch, not a tag. Ancestry counts only from the
  default, a declared integration line or `release/*` (`_holder_allowed`, `:606-610`).

## 4. The record

- **Location:** `untracked/branch-inventory/superseded-proofs.json`, next to the inventory
  cache, using its pattern (`core/branch_inventory.py:893-901`): a versioned key, and
  entries pruned on save when their branch tip is gone (`:858-867`). Gitignored and per
  repository; deleting it only costs re-work.
- **Key** (review items 1 and 6):
  `<proof algorithm version>:<git version>:<scope>:<admission config digest>:<branch tip>:<holder name>:<holder tip>`.
  - The **scope** (LOCAL or REMOTE) is in every key. The two proofs count different
    things: LOCAL counts commits a holder contains by identity, plus loose merges
    (`:1396-1399`); REMOTE counts only verbatim patch-equivalents (`:1394-1395`). So a
    local record must never be read in a remote proof.
  - The **admission config digest** covers `integration_lines`, the remote's name and
    the protected names.
  - The **git version** is in the key because the patch-id output is git's
    (`--verbatim` needs git 2.40 or later).
  - Not the daemon version (agreed by .2 and the coordinator): it would discard every
    record at each release, and the live re-check already makes a forgotten algorithm
    bump a refusal, not a delete.
- **Value:** the covered commit set, as full shas.
- **Writing:** atomic (a temporary file, then rename) under a lock. A file that is torn,
  unparsable or of an unknown version is read as empty.

## 5. Invalidation

| Change                                  | Effect                                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| The branch tip moves                    | Every key for the branch misses. The old entries are pruned on save.                                                |
| The default moves, forward or rewound   | No record is stale: the unique set is recomputed live, and a covered set is a fact about two fixed tips.            |
| A holder moves                          | Only that holder's key misses, and its check runs again.                                                            |
| A holder joins or leaves                | A new holder's check runs. A gone holder fails the live admission filter, so its record is never used for a delete. |
| A holder is deleted on the server only  | The live `ls-remote` check rejects it before any delete.                                                            |
| The scope or admission config changes   | The key misses.                                                                                                     |
| The algorithm or git version changes    | The key misses.                                                                                                     |
| The file is corrupt or an older version | It reads as empty; everything is checked again.                                                                     |

## 6. Slices, fairness and the lock

- Each `decide_deletions` call keeps a wall-clock slice, 20 s today, so a hook-time
  caller stays inside its deadline. A slice now ends with its work recorded.
- Order inside a slice: the plain-no check for every branch first, then holder checks,
  taking the branch with the least recorded progress first, not name order.
- The command-line routes (`delete-branch`, `branch-sweep`, the reaper, branch cleanup)
  run slices back to back until every branch is judged, printing progress after each
  ("judged 12 of 40 branches, 230 of 900 holder checks").
- **The lock** (review item 7d): any lock on the main checkout is taken per slice and
  released between slices, so a long run never holds it for more than one slice.
  Interrupting a run loses only its current holder check.
- A branch left unjudged when a run is stopped is refused with its progress and the
  advice that a re-run continues from there, instead of "ran out of time".

## 7. Where records are read

Every reader goes through `decide_deletions` (directly, or through
`decide_local_batch` at `core/branch_cleanup.py:1081` and `_decide_local_batch` at
`core/branch_handover.py:286`), so the invariant holds for all of them by construction.
The list is for the review (review item 7c), checked a second time by .2 against
`origin/main`; .2 checks it again in code review.

**Hook-time: one slice.** If the live re-check of the deciding holders does not finish
inside what is left of the slice, the branch is refused, which is the safe direction.

- `daemon/branch_safety.py:1216` (`_local_decision`, from `:1171`): the PreToolUse
  decision for a typed `git branch -d`, inside the 20 s chain. Its live re-check can
  afford the deciding holders only, one to three in practice, at three to five git
  processes each. It never runs a fresh full search inside the hook: an unrecorded
  branch gets the slice's plain-no check and the holder checks that fit, and a branch
  left unproven is refused, naming the CLI route that finishes it.
- `delete_command` (`core/branch_cleanup.py:1022`), called by `core/branch_sweep.py`
  from the SessionStart branch sweep: builds an advice line only.
- `delete_if_merged` (`core/branch_cleanup.py:1217`), called by the WorktreeRemove
  handler.
- Branch handover (`core/branch_handover.py:286`, `:290`, `:381`, `:547`, `:581`),
  reached at hook time from `core/branch_hygiene_runner.py` and
  `core/idle_agent_worktrees.py`, and from the CLI.
- The worktree reaper (`core/worktree_reaping.py:366`, `:484`, `:1410`) and park
  (`core/branch_park.py:1309`): one branch per call. When the CLI runs them, they are
  sliced as below.

**CLI routes: slices until done (section 6).**

- `clean_sweep` (`core/branch_cleanup.py:1633`, through `_kept_with_release` and
  `release_kept_branch`, `:1383`, `:1461`) and its bulk apply (`_run_batch`, `:2026`).
- The remote-scope cleanup (`core/branch_cleanup.py:2071`) and the remote proof
  (`core/remote_branch_proof.py:488`).

**A shared reader that deletes nothing:** the in-run holder wording (`_superseded`
with `batch=()`, `core/branch_delete_decision.py:1445`) may read and write records. That
is safe: the key holds no batch, and admission is re-checked live before any delete.

**Not a reader, and staying outside the design:** the stop guard
(`core/branch_stop_gate.py:568` calls `judge_stop`, `core/branch_stop_guard.py:662`,
which runs no proof). The owner-approved delete (`core/branch_approved_delete.py`),
which deletes through `push_leased_deletes` after an owner-approved cite, with no
`decide_deletions` call; an owner's approval is not a proof, and no record may ever
stand in for one.

## 8. Tests wanted before code (review item 7a)

- **A differential test:** for each row of section 5, plus a scope switch, a holder
  joining the batch, a default rewind, a holder deleted on the server only, and a
  corrupt or old-version file, a warm run's decisions equal a cold run's, and never
  delete more.
- The plain-no conditions of section 2, each with a red case: a rename, a mode-only
  change, a commit hidden by history simplification, a merges-only unique set, and an
  empty commit.
- An atomic-write and lock test, and a torn file read as empty.

## 9. Scratch, the same design and the same invariant

- The sweep already resumes by entry: `untracked/scratch-sweep-cursor.json`
  (`core/scratch_walk_cursor.py`, `scratch_sweep.py:540-573`).
- **Retire has no cursor and walks the whole root (#1051).** Retire walks only the
  entries it is asked to retire, plus the session-directory facts it needs.
- **Per-entry records may skip work only for entries the sweep keeps** (review item 4).
  A directory's mtime does not change when a file in a subdirectory changes, so a record
  keyed by it can be stale while an agent writes inside the entry. Any entry about to be
  removed or archived is walked live first. A record can only spare re-walking an entry
  that is being kept.
- **One entry larger than a whole slice** gets a cursor inside it, so it is walked
  across runs instead of staying STUCK. Coordinator ruling (b): it ships in this plan,
  built after the rest (PLAN.md Task 2.7). Its removal still needs a live walk to the
  end. The sweep reported 19 STUCK entries at session start on 2026-12-22.
- **#1050**, a plain file classified UNCERTAIN, is a classifier bug, fixed on its own
  terms before this.

## 10. Order of the work, red tests first

1. The plain-no check, with its conditions (Task 2.3).
2. The record, the live re-check and resume inside `decide_deletions`, with the
   differential test (Tasks 2.1-2.2).
3. CLI slices until done, with progress and the per-slice lock.
4. Scratch retire on the cursor, with records for kept entries only (Task 2.6, with
   #1051).
5. The cursor inside one scratch entry (Task 2.7).

The 900 s holding-area test cap (Task 2.5) is a separate small PR before the cut.

## Not in scope, noted

`write_merge_proofs` (`core/branch_inventory.py:915`) has no caller in `src` or
`tests`, so the inventory's `proofs` key is read but never written. It is filed as
#1057 and not folded into this plan.
