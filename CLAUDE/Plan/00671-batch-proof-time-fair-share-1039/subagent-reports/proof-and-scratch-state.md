# Proof and scratch-scan state, as found on main at 900245c60

A read-only research report for Task 1.3, read from source with file:line. Claims
marked (checked) were re-read against the source by the seat that wrote the design note. All paths are under
`src/claude_code_hooks_daemon/`.

## 1. Proof internals

- `_ProofBudget` (`core/branch_delete_decision.py:1029-1034`) only records time; it does
  not divide it (checked). There is one absolute `deadline = clock() + budget` (`:519`),
  and each branch's `_superseded` runs against whatever is left of it. `proofs.spent`
  (`:756`) only words the refusal (`:723`, `:745-751`). Branches are judged in sorted
  name order (`:486`, `:524-552`). The budget is `CHAIN_DEADLINE_DEFAULT = 20`
  (`constants/timeout.py:133`, checked).
- What each branch costs in `_search_holders` (`:1338-1409`):
  - A fixed set of steps: two `rev-list` calls (unique commits, and merges against the
    default, `:1354-1355`), `merge-base` (`:1358`), optionally `ls-remote --tags` plus
    `for-each-ref` (`:1374-1376`), and one `diff-tree -p | patch-id --verbatim` over the
    branch's own commits (`:1385`, `_verbatim_ids` `:1176-1205`).
  - Then, for each holder up to `MAX_SUPERSEDED_HOLDERS = 100` (`:1019`, `:1383`):
    `git cherry` (`:1389`), a merges `rev-list` (`:1390`), and in `_inexact` a
    `rev-list --cherry-mark` plus another diff-tree/patch-id pass (`:1215-1232`).
  - So the expensive step is walking the holders. The search stops early only once
    every commit is covered (`:1407`).
- Caches:
  - Inside the proof there is only `_RUN_READS`, a cache of `ls-remote` reads for one
    block (`:222-245`, `:1083-1111`). Nothing caches patch-ids or verdicts across runs.
  - `untracked/branch-inventory/cache.json` (`core/branch_inventory.py:117`) holds
    `pairs`, `containment`, `park_counts` and `proofs` (`:858-868`), with
    `_CACHE_VERSION = 7` (`:121`).
    - Proof keys are `PROOF_ALGORITHM_VERSION:tip:sorted default shas` (`:893-901`,
      checked).
    - Entries whose tip is no longer live are pruned on save (`:858-867`).
  - `write_merge_proofs` (`:915`) has no caller in `src` or `tests` (checked). Only
    `read_merge_proofs` is used (`core/branch_creation.py:862`).
- A plain "no": there is no short-circuit today. A no is the holder loop ending with
  commits still uncovered (`:1409`).

## 2. Branch state the daemon already persists

- **Creator and touch records:** git config `branch.<name>.hooksDaemonCreator`,
  `hooksDaemonCreated`, `hooksDaemonRoute` and `hooksDaemonTouchedBy`
  (`core/branch_records.py:48-51`). Keyed by name, not tip.
- **Park records:** `branch.<name>.hooksDaemonParked` (the sha), plus `ParkedReason`,
  `ParkedAt` and `ParkedBy` (`core/branch_park.py:66-70`). History lives in
  `[hooksdaemon "park-<first tip>"]` (`:95-104`).
- **`RejectStore`:** one JSON file per record at `<state_dir>/<kind>/<id>.json`
  (`core/branch_reject.py:745-776`). It is written atomically, and `state_dir` defaults to
  `untracked/branch-reject-state` (`config/models.py:2652`). Verdicts carry `tip`
  (`:433`) and are final for that tip (`:92`).
- **Ledger side-file:** `untracked/<stem>.pending<suffix>` (`:125-128`, `:3455-3458`).

## 3. Scratch scan

- **The sweep resumes by entry:** `untracked/scratch-sweep-cursor.json` maps each root to
  the first entry not yet started (`core/scratch_walk_cursor.py:1-27`, `:55-77`;
  `core/scratch_sweep.py:540-543`; saved through `core/scratch_apply.py:715-716`). The
  entry that spent the budget is retried only after the walk wraps round (`:569-573`).
- **No per-entry verdict cache:** every entry the walk reaches is judged fresh.
- **Entries past the deadline:** they get a STUCK row (or LIVE, by root ctime), and the
  report says INCOMPLETE (`scratch_sweep.py:14-16`, `:853-897`, `:1373`).
- **Retire:** it passes no walk cursor and walks its own session first through
  `priority_session` (`core/scratch_retire.py:377-392`).
- **`untracked/scratch-inventory.json`:** a report snapshot (`core/scratch_inventory.py:1-9`,
  `:199-208`, `:245-263`). Only the cap guard and session start read it; it is never used
  to skip work.

## 4. Callers of `decide_deletions`

- `decide_local_batch` (`core/branch_cleanup.py:1060-1098`) and its copy
  `_decide_local_batch` (`core/branch_handover.py:364-396`) already retry. Each decides
  the batch, re-decides every unproven branch alone with the full budget, and then
  decides the passing set again.
- `core/branch_cleanup.py:2071` (remote scope) makes one batch call with no retry.
- `core/worktree_reaping.py:366`, `:484` and `:1410` decide one branch per call.
- `core/branch_sweep.py` never calls it. A branch it does not reach within
  `branches.sweep.budget_ms` is UNCLASSIFIED (`core/branch_inventory.py:17`, `:154`).
