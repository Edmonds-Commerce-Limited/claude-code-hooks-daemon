# Seat .4 handoff — Plan 00665 branch hygiene, batch 2 for v3.80.0

This is a restart handoff for the worker seat `claude-code-hooks-daemon.4`. Keep it current until v3.80.0 publishes. Private detail stays in the evidence store; this file stays neutral.

The owner's rulings for the night (2026-12-14): branch hygiene must be fully solved in this release, and correctness comes before the deadline. The seat runs unattended. Nobody asks the owner anything live; anything that needs a human goes on the morning list. On a failure, fix it and re-check; never ship around a failed check. A known failure does not count as green. Every stage is reported to the coordinator.

## Branches and SHAs

| Ref                            | Role                                           | State                                                                         |
| ------------------------------ | ---------------------------------------------- | ----------------------------------------------------------------------------- |
| `fix/s2-create-undo-ssh-proof` | the ONE hand-over branch for .2                | pushed; worktree `untracked/worktrees/s2-g9`; SHA `533b2fffb` sent 00:05Z     |
| `2df7c1dfc`                    | batch-1 hand-over SHA, the base of batch 2     | re-checked: re-check 1 FAIL (loss), re-check 2 FAIL, audit pass 3 NOT READY   |
| `6679bd763`                    | an empty probe commit from a reviewer incident | left in history by ruling; no rewrite                                         |
| `origin/feat`                  | the incident branch at `6679bd763`             | owner approval Q25; deleted through the approved route after v3.80.0 installs |
| `bb840f142`                    | release/3.80.0 tip used for comparison runs    | read-only comparison point                                                    |

## Batch 2 change map (2df7c1dfc..50b2e3f99)

- `6679bd763`: empty probe commit, left in history by ruling.

- Batch 2: `e92c290be`, `dba4740a1`, `07df749bc`, `61c722766`, `a913fbafc`, `2c61f944d`, `e7d6f4c85`, `5d1ffa989`.

- Fix round 1, `7219a6829`..`f4e445485`: the shared ref-name resolver and short-flag reader at every ref guard; the ledger reads the live default.

- Fix round 2, `f757f6122`: git long options resolve by unique prefix; pull refspecs go through the fetch path.

- `5dbe03136`, `e5fb14efa`: a checkout/switch value letter ends the force-flag cluster.

- The six full-suite failures .2 found: `26f7a826f`, `93d3acd22`, `04d4ff9d2`, `fb76de623`, `e684bf609`, `2280e4963`, `27925965d`, `44eeca041`, `10671cf31`, `9d042a488`.

- QA rule change, `870fce372` and `3b72a0ee2`: return-none-on-error is satisfied only by an in-body `log_and_continue` that passes the caught exception at warning or above.

- `ee6ccb9a6`: the budget checker trusts a scaler only in its defining file or an importer of it.

- `911ce279a`: the corpus test reads HEAD from its own fixture repo.

- `9198f1a66`: the changed-tests map declares the refused-forms test.

- Integration fixes:

  - `b3a98b6bf`: terminal ALLOW. Proven not a loss route: `allow_is_final` is set only on PermissionRequest, and a mutation test shows the test still catches a final ALLOW. The test attributes the refusal by rule ID.
  - `25d44039a`, `ab9f9c046`, `0149fd522`, `bb6382601`: the detached-HEAD guard. Priority 20 (Safety band), a deny acceptance test, a guidance verdict, a handler-reference section. It judges only a git command head, through the shared wrapper table, and allows `--dry-run`/`--help`.
  - `2b87ec35d`: typed `-d` follows the decided model; `delete-branch` is proven on a merged branch.

- `fa2606a54`, `50b2e3f99`: the playbook harness runs each probe against a private daemon in its own fixture repo (named branch, empty pool, its own ledger).

- Found by the final full run and fixed at the cause: `cd5cfa3a7` (bulk clean keeps and reports a branch whose ref check timed out), `15ea3261e` + `533b2fffb` (a background hygiene thread is joined at test teardown, with a clock bound at import), `4399418d3` (the fixture's probe carries the test-probe marker).

- `feb4efb0c` + `5180f41d9`: a Read/NotebookEdit not-judged change, reverted by the coordinator's ruling and held for an owner decision against owner ruling A1 (Plan 00483, `OWNER-RULINGS-261005.md`). Re-applying it is one revert of the revert.

## State (00:05Z)

The SHA `533b2fffb` went to the coordinator and .2 in three teamchat messages (the text is in `untracked/scratch/s-20261213T221121Z-437aabf5/b9/sha-[123].txt` in s2-g9). Every check at the tip is green apart from runner-only failures. Each was independently reviewed.

## Next

1. Re-checks 1 and 2, audit pass 4 (which reviews the QA rule change separately) and .2's lanes run on the SHA. Answer their findings and report each.
2. File the follow-ups listed under Known limits, with neutral wording.
3. Morning list (for the coordinator to put to the owner): whether Read and NotebookEdit should deny when the guard cannot judge the call (commit `feb4efb0c`, reverted), and whether #516's Write/Edit carve-out from A1 had the owner's approval (none found on record).

## Known limits for the hand-over

- Verbatim, for .2: "The force-reset refusal recognises command spellings; some agent-typed forms are not yet refused. #700 tracks the structural fix (a git-level hook that refuses any ref update that drops commits)."
- The #694 to #698 line goes in .2's docs-only merge, as already agreed.
- The detached-HEAD guard's wrapper coverage: goes under the same neutral Known Limits wording, with an issue that lists no forms.
- A hung background hygiene thread should be reported once at teardown, not waited on in every later test of the worker. To be filed.
- Error-hiding scanner: shadowing the caught name by import-as, def/class or a match capture is not yet treated as rebinding. To be filed.
- Budget checker: an importer that also defines a same-named function is still trusted. To be filed.

## Runner-only failures (not code)

- `test_project_containment` polluter pair and `test_run_test_matrix` (two cases): a child pytest imports `/workspace/src` through the shared venv. .2's own-venv lane settles these.
- `test_forwarder_jq_free` (six cases): fails identically on `bb840f142`; passes in .2's lane. Filed as #701.
- `test_project_context_isolation` (five cases): the same child-pytest source mismatch; fails identically on `bb840f142`.
- The secret-guard evaluation-deadline test runs close to its budget on a loaded host, the same on the release tip. Filed as #702.
- Acceptance skips are all environmental: no live daemon socket in a checker checkout, or no built relay. None is a branch-hygiene check.
- The playbook harness skips in a checkout with no live daemon socket; since `fa2606a54` it starts its own private daemon.

## Reviewer probe rules (binding after the 16:30Z incident)

- No `cd` at all. Use absolute paths and `git -C`.
- Put `GIT_CEILING_DIRECTORIES=<probe root>` on every git call.
- Run `git init` first. Before each block, check that `rev-parse --show-toplevel` prints the probe path.
- No `git config`; set identity with `-c`. No network URL and no `gh`. Use `&&` chains only.
- Never touch `/workspace` or any of its worktrees.

## Working tips

- `git -C <dir> commit -- <paths>` is refused (R-SECRET-BASH-MENTION, false positive). Commit from the worktree root with plain `git commit -m ... -- <relative paths>`.
- A checkout chained with anything else is refused as R-GIT-CHECKOUT-DISCARD. Run `git -C <checker> checkout --detach <sha>` on its own.
- Foreground calls of 40 s or more are refused; run tests in the background, in chunks under 590 s, at most about six at once.
- Builders cannot push (by brief) and their stop guard complains; push their commits from here after each one. Their final reports sometimes say "as in my earlier message": read the commits instead.

## Follow-up issues filed

- #694, #695, #696, #697 and #698: audit items 3-4, 3-5, 3-6, 3-8 and 3-11.
- #699: the safe-mode handler accepts a `set -e` prelude on a `cd` chain.
- #700: a reference-transaction hook as the structural answer to command-spelling guards.
- #701: the forwarder status-line tests depend on the checkout's relay binary.
- #690, #691 and #692: secret-guard known limits, with detail in the evidence store.

## Niggles to record

- A quoted-heredoc teamchat body naming the stash command was refused by the installed stash guard.
- A teamchat body naming the release line plus `merge --no-ff` was refused as a write to a protected file.
- A teamchat body naming a checkout cluster with `f` was refused by the installed force guard (fixed in `5dbe03136`).
- R-GIT-CHECKOUT-DISCARD over-refuses a checkout chained with other commands.
- `git -C <dir> commit -- <paths>` is refused as unplaceable.
- The installed v3.79 cleanup_after_merge deleted a branch in a probe repo while origin was rewound. Nothing was lost, and v3.80 refuses it.
- The pre-push hook skips its merge-commit check when the plan worktree has no venv.
- A builder wrote one block of a test fixture with a one-off Python rewrite instead of Edit/Write (disclosed; content reviewed).

## Evidence

Private evidence: repo `untracked/coord-evidence`, branch `evidence/secreview-664-r5`. Audit reports: `untracked/scratch/s-20261213T221121Z-437aabf5/audit-pass2.md` and `audit-pass3.md` in s2-g9. Reviewer reports are auto-saved under `/workspace/untracked/agent-reports/auto/`.
