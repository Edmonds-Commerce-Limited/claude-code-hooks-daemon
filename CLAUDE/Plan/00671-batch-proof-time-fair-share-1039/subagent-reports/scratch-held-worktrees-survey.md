# Survey: which worktrees are "held by scratch", and what holds each

Read-only survey, run 2026-12-22 against `/workspace` (main at 900245c60, origin/main
committed 13:47 UTC). Nothing was removed, pruned or applied.

What was counted, and by what:

- **Registrations**: `git -C /workspace worktree list --porcelain`. That gave 66 records:
  main, 63 checkouts under `untracked/worktrees/`, `.claude/worktrees/` and
  `untracked/held-drafts/`, and 2 nested inside a worktree's own `untracked/scratch/`.
- **Reaper verdict**: a dry run of `bin/hooks-daemon worktree-reap --only <name> ...` (no `--reap`),
  in four parallel batches. A single dry run over every worktree hit its `timeout` and printed
  nothing.
- **Which entry holds each one, and its verdict**: the reaper's KEEP line does not say this (see
  finding F1). I got it by calling the same function the disposal uses,
  `merged_worktree_disposal.scratch_keeper(worktree, project_scratch_config(/workspace))`, from
  the daemon venv. It ran over all 54 worktrees whose `untracked/scratch/` is not empty. The
  function names only the **first** entry that is not DISPOSABLE, so a worktree may hold more
  held entries than the one shown.
- **Is the work held elsewhere?** Per worktree I ran `git merge-base --is-ancestor HEAD origin/main`,
  `git status --porcelain` (which does not list ignored scratch) and
  `git branch -r --contains <tip>`. All are read-only.
- **Where "27" comes from**: issue #1060's body says "about 27 worktrees are reported as held by
  scratch". It names no command (checked: I read the issue body). No source string says "held by
  scratch". `git grep -i "by scratch" -- src` finds only unrelated help text, so the number is a
  human summary of reaper output from an earlier date. **Today the reaper names `untracked/scratch/`
  in 49 KEEP lines, and for 39 of them it is the only blocker** (checked).

## Which meaning of "held by scratch" applies (step 1)

- **(b) applies to 49 worktrees: a worktree under `untracked/worktrees/` or `.claude/worktrees/`
  kept because of its OWN `untracked/scratch/`** (checked).
  - The path: `cli.py:12586` passes `merged_leftovers_disposable`, then
    `merged_worktree_disposal.py:1126` calls `_scratch_expired`. That needs every due entry to be
    past the 24h TTL and DISPOSABLE, judged by the sweep's verdict (`_verdict_hold`, `:646`,
    which uses `_entry_hold`, `:621`).
  - Any symlink or keep marker makes the TTL step fail outright (`:597-598`).
  - When disposal is refused, `worktree_verdict.py:220-227` gives KEEP/DIRTY.
- **(a) applies to only 2 registrations: a detached worktree whose checkout is INSIDE a scratch
  entry** (checked).
  - Code: `scratch_repos.py:289-291` (`releasable_worktrees`, pruned only when the entry is
    deleted) and `scratch_apply.py:474` (UNCERTAIN and REFERENCED entries are held, never deleted).
  - No registered worktree lives in the main checkout's `/workspace/untracked/scratch/`.
  - Case 1: `/workspace/untracked/worktrees/fix-224/untracked/scratch/red-224`. HEAD 93f94dbfb is on
    origin/main, with 2 modified tracked test files. It sits in fix-224's scratch, so it is
    case (a) nested inside a case (b).
  - Case 2: `/workspace/untracked/worktrees/s2-g9/untracked/scratch/base4f`. Git marks it
    `prunable`: its parent `s2-g9` no longer exists on disk. Releasing it needs a
    `git worktree prune`. No scratch entry holds it.
  - #1060's closing paragraph ("A scratch-held worktree is a detached-worktree repository inside
    a scratch entry") therefore describes 2 records, not the reported population.

## Group A: an UNCERTAIN plain entry, "covered by no proof" (37 under the reaper, plus 2 outside its roots)

The work is held elsewhere in all 37: the tip is on origin/main and nothing tracked is changed
(checked). "Other blockers" lists the non-scratch paths the reaper also names. Those stay held even
if the scratch goes.

| Worktree (under `/workspace/`)                     | First held entry                             | Verdict (reason)            | Other blockers                                 |
| -------------------------------------------------- | -------------------------------------------- | --------------------------- | ---------------------------------------------- |
| .claude/worktrees/agent-a72d0f3f9c673d11f-df7f5e19 | aw-mypy.txt                                  | UNCERTAIN (1 path no proof) | none                                           |
| .claude/worktrees/agent-a8f62475f8e0fb05e-cefa6ed3 | a6                                           | UNCERTAIN (22 paths)        | none                                           |
| .claude/worktrees/agent-ada0951466f6254be-f8870561 | s-b10                                        | UNCERTAIN (11 paths)        | none                                           |
| .claude/worktrees/agent-ae1334f5944d7e90e-2a17d65b | ledger-tests.txt                             | UNCERTAIN (1)               | none                                           |
| .claude/worktrees/agent-ae816fd1037c50206-f0e98b6a | a2                                           | UNCERTAIN (12)              | none                                           |
| untracked/worktrees/478-pattern                    | all.txt                                      | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-22                         | diff.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-516                        | batch1.txt                                   | UNCERTAIN (1)               | 6 `untracked/scratch-*.txt`                    |
| untracked/worktrees/fix-617-732                    | review-8a3d.txt                              | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-619                        | m619.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-728                        | green744.txt                                 | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-731                        | g731.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-739                        | all1.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-751                        | c.txt                                        | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-752                        | green788.txt                                 | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-757                        | c.txt                                        | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-760                        | c.txt                                        | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-779                        | files779.txt                                 | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-780                        | c2.txt                                       | UNCERTAIN (1)               | untracked/scratch-venv.txt                     |
| untracked/worktrees/fix-784                        | g1.txt                                       | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-790                        | c2.txt                                       | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-791                        | s-20261210T131246Z-437aabf5/review-791-tests | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-793                        | s-20261210T131246Z-437aabf5/review-793       | UNCERTAIN (3)               | none                                           |
| untracked/worktrees/fix-797                        | s-20261210T131246Z-437aabf5/review797        | UNCERTAIN (2)               | none                                           |
| untracked/worktrees/fix-821                        | review-821                                   | UNCERTAIN (1)               | agent-reports/, config-changes/, spend-ledger/ |
| untracked/worktrees/fix-868-869                    | all.txt                                      | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-cherry                     | base.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-routes                     | g3.txt                                       | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-sides                      | all.txt                                      | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/fix-sweep                      | k0.txt                                       | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/guard-certain-roots            | impl-664-r3-report.md                        | UNCERTAIN (1)               | untracked/config-changes/                      |
| untracked/worktrees/plan-00649-build               | cli-wrap.sh                                  | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/plan-00653-ci-batching         | c674.txt                                     | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/s2-gql                         | a3-review                                    | UNCERTAIN (2)               | untracked/m.txt, t.txt, t2.txt                 |
| untracked/worktrees/s2-group-c                     | 261213-a111a47fb23396121-handoff.md          | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/s2-group-d                     | d2.txt                                       | UNCERTAIN (1)               | none                                           |
| untracked/worktrees/s2-misc                        | bis1.txt                                     | UNCERTAIN (1)               | .venv/                                         |
| untracked/held-drafts/rv10 (outside reaper roots)  | old.txt                                      | UNCERTAIN (1)               | 1 dirty path                                   |
| untracked/held-drafts/rv21 (outside reaper roots)  | old.txt                                      | UNCERTAIN (1)               | 1 dirty path                                   |

Count: 37 reaper-covered (31 with scratch as the only blocker), plus 2 in `held-drafts/` that
worktree-reap does not cover at all.

What would release them:

- **#1060** (plain scratch left by a finished session) is the candidate for 34 of the 37. Their
  held entry is a plain file or directory at the top of the worktree's scratch root, in no
  session directory. This is inferred: #1060 is worded about finished *sessions*, and whether its
  fix covers sessionless top-level entries in a *worktree's own* scratch root is not stated.
- **#1050** (retire your own session's plain scratch) could only reach fix-791, fix-793 and
  fix-797. Their entry sits in `s-20261210T131246Z-437aabf5`, and this session's id also starts
  `437aabf5` (checked from the task-output path). This is inferred: retire acts on the caller's
  session directory in the main scratch root, and nothing shows it reaches a linked worktree's
  scratch.
- **#1051** (STUCK on a git status timeout) releases none. No entry anywhere was STUCK (checked).

## Group B: the scratch root holds a symlink, so the TTL step refuses outright (6 under the reaper)

`scratch_keeper` gives "inside its 24h TTL (or holds a symlink or keep marker)". Every file is days
old and none of these roots has a `.scratch-keep` (both checked with `find`), so the symlink is the
cause. The links are test fixtures such as `proj/a/dl`, `loop` and `.claude/init.sh`. The work is
held elsewhere: each tip is on origin/main and nothing tracked is changed (checked).

| Worktree (under `/workspace/untracked/worktrees/`)         | Symlinks in scratch | Newest file | Other blockers            |
| ---------------------------------------------------------- | ------------------- | ----------- | ------------------------- |
| fix-224 (also holds the nested worktree red-224, case (a)) | 2                   | 2026-12-16  | none                      |
| guard-certain-roots-r2                                     | 93                  | 2026-12-13  | none                      |
| guard-read-root-resolution                                 | 13                  | 2026-12-12  | untracked/config-changes/ |
| plugin-system-design                                       | 9                   | 2026-12-13  | scripts/perf/.mypy_cache/ |
| relay-direct                                               | 331                 | 2026-12-12  | none                      |
| s2-c8                                                      | 4                   | 2026-12-14  | none                      |

Count: 6. guard-certain-roots-r3 has the same symlink hold (13 links), but the reaper keeps it
first for 1 unmerged commit, so it is not counted here. Fix: none known; this needs a new issue.
A symlink inside a scratch entry keeps the whole worktree forever, because the TTL path gives no
verdict on it (`merged_worktree_disposal.py:597-598`).

## Group C: REFERENCED, a tracked file names the entry (3)

| Worktree                           | Entry  | Reason                                                                                     | Other blockers           | Work held elsewhere |
| ---------------------------------- | ------ | ------------------------------------------------------------------------------------------ | ------------------------ | ------------------- |
| untracked/worktrees/fix-816        | red    | 18 tracked lines, first a Completed plan report                                            | untracked/agent-reports/ | yes (checked)       |
| untracked/worktrees/release-3.80.9 | qa.txt | 81 tracked lines, first `.claude/project-handlers/pre_tool_use/test_enforce_llm_qa.py:478` | none                     | yes (checked)       |
| untracked/worktrees/s2-accept      | a.txt  | 32 tracked lines, first `tests/unit/utils/test_scratch_dir_creation.py:160`                | 10 more untracked paths  | yes (checked)       |

Count: 3. The "references" are generic names (`a.txt`, `qa.txt`, `red`) appearing in test
fixtures and old reports. That they name the main checkout's scratch and not these worktrees' files
is inferred and was not traced. Fix: none known; this needs a new issue about matching references
by basename against a worktree's own scratch.

## Group D: within its TTL (1)

| Worktree                    | Reason                                                                                                                      | Work held elsewhere                                                                         |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| untracked/worktrees/fix-895 | Its newest scratch file was written on 2026-12-22, so the scratch TTL has not passed. No symlink, no keep marker (checked). | yes: tip on origin/fix/895-reject-store-of-the-request and origin/release/3.80.16 (checked) |

It releases on its own once the TTL passes, if its entries then prove DISPOSABLE (inferred).

## Group E: scratch holds nothing, but the dry run still prints KEEP (2)

| Worktree                                    | What was found                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| untracked/worktrees/fix-1058                | Dry run prints `OFFER ... --reap deletes its untracked leftovers ... and removes it` and then `KEEP ... holds 1 path(s): untracked/scratch/`. Its scratch holds only a session manifest. `merged_leftovers_disposable` = True (checked). The KEEP is a dry-run artefact: `cli.py:12651-12681` prints the offered disposal, does not delete in a dry run, then falls through to `if verdict.blockers:` and prints KEEP. Tip on origin/fix/1058 and origin/release/3.80.16. It is not really held (inferred). |
| untracked/worktrees/a1-merged-delete-report | Scratch holds only a manifest-only session directory. `scratch_keeper` = None and `merged_leftovers_disposable` = True (checked), yet the dry run printed KEEP with no OFFER. No live process has its cwd inside it (checked via /proc). Tip on origin/main. **Cause not established**: probably a refusal inside `dispose_leftovers` (merged proof or live/lock read) whose lines were the blockers line.                                                                                                  |

## Findings beyond the grouping

- **F1** (checked): the reaper's KEEP line never says which scratch entry holds a worktree, or why.
  `worktree_judging.py:174` and `cli.py:12680` both call `branch_cleanup.blockers_line(path, blockers)`
  without the `scratch` argument, so the keeper text (`branch_cleanup.py:1283`) is never added. That
  is why nobody could see what holds these worktrees. Fix: none known; this needs a new issue.
  It is related to #1046 but not the same.
- **F2** (checked): one `worktree-reap` dry run over all 63 worktrees hit its timeout before
  printing anything. Use `--only` batches to get a result.
- **F3** (checked): #1056 and #1046 release none of the 49 directly. Every scratch-held worktree is
  detached or has a branch already held on a remote, and none is held for regenerable output alone.
  Several do also carry regenerable paths (`.venv/`, `.mypy_cache/`) that #1046 concerns.
- Not held by scratch, but counted near it: perf-sli, rel380-fold, guard-certain-roots-r3,
  release-3.80.16, fix-974 and fix-1050 are kept for unmerged commits or dirty tracked paths.
  agent-a49c767f…, agent-a99f76a4…, 799-footprint and release-practice are kept for ignored files
  under `untracked/` outside scratch. The 4 `held-drafts/` worktrees are outside the reaper's roots.

## Counts

| Group                                          | Count (reaper-covered)                            | What would release them                                                    |
| ---------------------------------------------- | ------------------------------------------------- | -------------------------------------------------------------------------- |
| A: UNCERTAIN plain entry                       | 37 (+2 held-drafts)                               | #1060 (34, inferred coverage); #1050 possibly fix-791/793/797 (inferred)   |
| B: symlink in scratch                          | 6                                                 | none known: needs a new issue                                              |
| C: REFERENCED by generic names                 | 3                                                 | none known: needs a new issue                                              |
| D: within TTL                                  | 1                                                 | the TTL passing                                                            |
| E: dry-run KEEP with no real scratch hold      | 2                                                 | fix-1058: none needed (`--reap` would remove it); a1: cause unknown        |
| **Total KEEP lines naming untracked/scratch/** | **49** (39 with scratch as the only blocker)      |                                                                            |
| Case (a), a worktree inside a scratch entry    | 2 (red-224 in fix-224's scratch; base4f prunable) | red-224: release fix-224's scratch (group B); base4f: `git worktree prune` |

## Claims not verified

- That the "27" in #1060 came from worktree-reap. The issue names no command or date.
- Whether #1060's fix covers sessionless top-level entries in a linked worktree's own scratch root,
  and whether #1050's retire can reach a linked worktree's scratch at all.
- That the REFERENCED matches are false positives. The matching code was not traced.
- Why a1-merged-delete-report is kept.
- Only the first held entry per worktree is known. Other UNCERTAIN, symlinked or REFERENCED
  entries in the same root were not enumerated.
- "Tip on origin/main" uses the local `origin/main` ref, which `git fetch --dry-run` reported
  as current.
