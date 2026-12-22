# Plan 00671 design note: resumable branch proofs

Task 1.3. It goes to the coordinator for a ruling before any code. The facts it rests on
come from `subagent-reports/proof-and-scratch-state.md` (file:line for each).

## What is wrong now

- `decide_deletions` gives a whole batch one deadline
  (`core/branch_delete_decision.py:519`). `_ProofBudget` (`:1029`) only records time
  spent; it never divides it. Branches are judged in sorted name order (`:486`), so the
  names at the end are starved.
- The expensive step is walking the holders in `_search_holders` (`:1386-1408`). There
  are up to 100 holders, each costing `git cherry`, a merges `rev-list` and an inexact
  `diff-tree | patch-id` pass.
- Nothing is saved between runs. A re-run meets the same limit at the same place, and a
  branch alone can still run out (#806: a plain "not merged" answer found only after
  the whole budget).

## The design

### 1. The unit of resumable work is one holder check

A branch's proof is a set of holder checks. Each one asks: does holder H at tip T carry
patch-equivalents of these unique commits of branch B at tip t? Each finished check is
recorded. A later run skips every check whose key is unchanged and spends its budget
only on new or changed holders. Progress is therefore monotonic, so a large batch always
finishes in a bounded number of runs. No result is guessed or reused across a change.

### 2. Plain "not merged" first, and it is sound

Before any holder walk, for each unique commit of B, take the paths it changes. Ask
once, across all holders, whether any holder's history ever touched each path:
`git rev-list -1 <holder tips> -- <path>`.

A patch-equivalent commit must change the same path. So if no holder's history touched
a path that a unique commit changes, no holder holds that commit, and B is refused as
"not merged: <commit> changes <path>, which no holder's history touches". This is a
proof, not a heuristic, and it runs in one path-limited walk instead of up to 100
holder walks. It answers fd.4's case directly: the branch's commit adds 10 new files
that no holder has ever had.

### 3. The verdict record

- **Location:** `untracked/branch-inventory/superseded-proofs.json`, next to the inventory
  cache, using its pattern (`core/branch_inventory.py:893-901`): a versioned key, and
  entries pruned on save when their branch tip is gone (`:858-867`). Gitignored, per
  repository, and safe to delete: deleting it only costs re-work.
- **Key:** `<PROOF algorithm version>:<branch tip>:<holder name>:<holder tip>`, with the
  holder check's result as the value: covers all, covers these patch-ids, or covers
  none. The plain-no result is keyed `<version>:<branch tip>:plain-no:<digest of the sorted holder tips>`.

### 4. Invalidation

| Change                       | Effect                                                                                                                                                                                                                                                                                                                                                                                         |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The branch tip moves         | Every key for the branch misses: the proof starts again for the new tip. The old entries are pruned on save.                                                                                                                                                                                                                                                                                   |
| A holder moves               | Only that holder's check misses and is re-run. Other holders' results stand: a check is a fact about two fixed tips.                                                                                                                                                                                                                                                                           |
| A holder is added or removed | A new holder's check runs. A removed holder's result is not counted, because the holder set is read live on each run. A plain-no result misses, because its key digests the holder tips.                                                                                                                                                                                                       |
| The daemon version changes   | **Recommended:** key on the proof algorithm's own version, bumped by any change to what a check decides, as the inventory cache does with `PROOF_ALGORITHM_VERSION`. Keying on the daemon version would throw away every record at each release (we cut several a week) and gains nothing when the algorithm did not change. If you prefer the daemon version anyway, it is a one-line change. |

A recorded **positive** answer is never trusted for a delete without a check: before a
delete, the deciding holder is re-read live at its recorded tip. That is one `rev-parse`,
the same freshness rule the live listing uses today.

### 5. Slices and fairness

- Each `decide_deletions` call keeps a wall-clock slice, 20 s today, so a hook-time
  caller (the stop guard) stays inside its deadline. A slice now ends with work
  recorded, not lost.
- Order inside a slice: plain-no checks for every branch first (cheap), then holder
  checks, taking the branch with the least recorded progress first, not name order.
  The head can no longer starve the tail.
- The command-line routes (`delete-branch`, `branch-sweep`, the reaper, branch cleanup)
  run slices back to back until every branch is judged. They need no hook deadline, so
  time is never a reason a CLI run ends unfinished. Each slice prints progress
  ("judged 12 of 40 branches, 230 of 900 holder checks"), and an interrupted run loses
  only its current check.
- An unfinished branch's refusal names its progress and says that a re-run continues
  from there, instead of "ran out of time".

### 6. Scratch, the same design

- The sweep already resumes by entry. `untracked/scratch-sweep-cursor.json`
  (`core/scratch_walk_cursor.py`, `scratch_sweep.py:540-573`) records where each root's
  walk continues. Its gaps:
  - **Retire has no cursor and walks the whole root (#1051).** Under the same design,
    retire walks only the entries it is asked to retire, plus the session-directory
    facts it needs. The 68 s whole-root cost for one file goes away.
  - **Verdicts are not cached per entry.** An entry walked in full gets a record keyed
    by its path and the walk's newest mtime and entry count. A later run re-walks it only
    when its directory's mtime has changed. This is a cheaper check, not a skip: a
    changed entry is always walked again.
  - **One entry larger than a whole slice stays STUCK** unless the walk can resume
    inside it. Coordinator ruling (b): a cursor inside the entry ships in this plan,
    built after the rest (PLAN.md Task 2.7), because an entry that stays STUCK forever
    would make time a limit again. The sweep reported 19 STUCK entries at session start
    on 2026-12-22.
- **#1050:** a plain file classified UNCERTAIN is a classifier bug. It is fixed on its own
  terms before this.

### 7. Order of the work, with red tests first

1. The plain-no check (closes fd.4's case alone; Task 2.3).
2. The holder-check record and resume, inside `decide_deletions` (Tasks 2.1-2.2).
3. CLI slicing until done, with progress lines (Task 2.4).
4. Scratch retire on the cursor and per-entry records (with #1051).
5. The 900 s holding-area test cap (Task 2.5) is separate and stays before the cut.

## Not in scope, noted

`write_merge_proofs` (`core/branch_inventory.py:915`) has no caller in `src` or
`tests`, so the inventory's `proofs` key is read but never written. It is either a gap
or dead code; it is reported separately and not folded into this plan.
