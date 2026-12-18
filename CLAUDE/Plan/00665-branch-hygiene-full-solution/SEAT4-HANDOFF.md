# Seat .4 handoff — Plan 00665 branch hygiene, batch 2 for v3.80.0

This is a restart handoff for the worker seat `claude-code-hooks-daemon.4`. Keep it current until v3.80.0 publishes. Private detail stays in the evidence store; this file stays neutral.

The owner's rulings for the night (2026-12-14): branch hygiene must be fully solved in this release, and correctness comes before the deadline. The seat runs unattended. Nobody asks the owner anything live; anything that needs a human goes on the morning list. On a failure, fix it and re-check; never ship around a failed check. A known failure does not count as green. Every stage is reported to the coordinator.

## Branches and SHAs

| Ref                            | Role                                           | State                                                                         |
| ------------------------------ | ---------------------------------------------- | ----------------------------------------------------------------------------- |
| `fix/s2-create-undo-ssh-proof` | the ONE hand-over branch for .2                | pushed; worktree `untracked/worktrees/s2-g9`; fix SHA `ff1950d24` sent 00:44Z |
| `533b2fffb`                    | the batch-2 SHA, superseded by `ff1950d24`     | not to be merged on its own                                                   |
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

## Fix SHA change map (533b2fffb..ff1950d24)

The coordinator's rule for this round: one decision with live proof on every delete and removal route. A remote-tracking ref holds a commit only at its remote's live tip, an unread remote holds nothing, and anything unreadable keeps the item or refuses.

- `4e1f131b3`: when the branch check fails for any reason other than "absent", it is no longer read as no branch; the forced-fetch refusal treats it as unresolved.
- `1c28cdc87` (C4-1): `unique_commit_reason` requires the live read; the idle reaper, handover, the clean sweep's removal and the WorktreeRemove hook all pass it.
- `785194543` (C4-2), `26c7c99ad` (A5, R10), `6062de262` (C3): docs and docstrings only.
- `6e22feec0`: the automatic record prune excludes stale tracking refs.
- `0857fbccd` (G1): a scratch clone of another repository that holds any commit tip is kept and reported.
- `9520c3b28` (S2): the scratch worktree release counts tracking refs only at the sweep's live-verified tip.
- `02e896c0a` (T3): a typed worktree removal excludes stale tracking refs; an unread remote or a failed listing refuses it.
- `ff1950d24`: prune tests for an unreadable remote and a failed listing.

Two independent whole-tree sweeps classified every "is this commit held" site: live-gated, a pre-filter followed by a live check, local-only, or not a delete path. The lists are in `subagent-reports/recheck1-live-holders-ff1950d24.md`.

## State (00:47Z)

- `ff1950d24` went to the coordinator and .2 in two parts (`b9/fix-sha-ff19-[12].txt` in s2-g9 scratch).
  - An accidental re-send of the old `533b2fffb` message went out first.
  - It was corrected at once (`b9/fix-correction.txt`), and the coordinator had already spotted it.
- Re-check 1 on `6062de262..ff1950d24`: PASS. Wide regression: 5434 passed, 3 skipped, 0 failed.
- The coordinator confirmed the SHA (193 ahead of release/3.80.0, 0 behind) and started audit pass 5.
- .2 merges `ff1950d24` `--no-ff` locally and holds its push and lanes until audit pass 5 says READY.
- Ruling: no pushes to the fix branch unless something is found.

## State (04:08Z)

- Audit pass 5 on `ff1950d24`: class 1: 0. Of its two class-2 findings, C5-1 was ruled not a finding (untracked scratch files fall under the scratch TTL contract, N880, and Fable's O10). C5-2 (CHANGELOG :71 plus the `gh_delete_routes` module docstring) was fixed by .2 on its release chain.
- Both of .2's lanes on `729c17e93`: green, except one `test_run_test_matrix` child timeout at 60 s, with a sibling hitting the same limit on rerun.
  - Measured like for like, T3 adds about 3 modules to the import. An earlier claim of 191 extra modules was a measurement error and was corrected to the coordinator and .2.
  - The timeout is environmental on that evidence. .2 times the release base `bb840f142` against ours to confirm.
- Local, NOT pushed: `035b6c226` on the fix branch. The child limit becomes `scaled_cpu_seconds(Timeout.REQUEST_LONG)`, test-only, as the coordinator ruled. Push after 05:30Z, only on the coordinator's word, telling .2 first.
  - The lazy-import change for T3 was built, shown to buy nothing, and reverted uncommitted.

## Next

0. PR #721 CI on `dd020afe3` (coordinator 07:01Z job, owner Q26: CodeQL green before merge). Local, NOT pushed yet: `8731d766b` (bandit: `ssh -G` through `git_repo.run_ssh_config`), `181410959` (magic values; the corpus check judges a temporary repo on an attached branch; worktree-name SHA-256 plus a callout 160 line; clear-text fixes: the word-list path message names the path's kind, and `protected_file_metadata` is renamed; three secret-guard scans made linear), `567b457bc` (review follow-ups). Independent regex review: approve, exhaustive old-vs-new equivalence. Local CodeQL: the 6 targeted alerts are gone. Umbrella issue #722 covers the other 13 alerts on main (not 15). E–G (.2's unit failures, coordinator 07:35Z) fixed in `ea574f558`. F was a test fault: the product follows ruling O5, and the test now pins a worker seat. The coordinator accepted this. On the coordinator's 07:36Z ruling the local whole suite was dropped. CI's static, pyright and docs llm_qa groups are green except plan_qa's 00662 header, which exists only on this branch and is already fixed on the release. Touched tests: 8599 passed. PUSHED at about 08:00Z, tip `ea574f558`; the SHA and the per-finding map went to .2 and the coordinator (`b9/ci721-report.txt`). Then the release tip c002f7390 failed the contracts smoke_test: the daemon bound its runtime-dir fallback socket (long runner path) and the smoke test only globbed the untracked dir. Fixed at the cause in `551bd85b6` (pushed about 08:30Z): `scripts/qa/resolve_daemon_socket.py` prints `paths.get_socket_path`, the smoke test asks it; tests first (`tests/unit/scripts/test_resolve_daemon_socket.py`). Product clients (init.sh, hooks, relay, CLI) already follow the daemon's discovery file. `scripts/debug_hooks.sh` still guesses: filed as #723 on the coordinator's ruling, unchanged. Next: answer .2's merge and the CI result on the release PR.
1. PR #721's CI failed pyright (11 errors in `src/` and `tests/`). `fb270a28c` fixes them at the cause and was pushed at 06:41Z, with the SHA sent to .2 and the coordinator. The whole tree is clean on pyright (0 errors; one warning that was already there), mypy, ruff and black, and the touched tests pass (296). The `checks docs` failure is .2's. Next: answer the CI re-run once .2 merges.
2. `035b6c226` was pushed at 05:32Z on the coordinator's 03:58Z word, and .2 and the coordinator were told. .2 merges it `--no-ff` and re-runs `test_run_test_matrix` plus unit-tooling in its venv. Answer that result and any lane findings; tell the coordinator and .2 before any further push to the fix branch.
3. The owner decided at 06:38Z (a verified human message, relayed by the coordinator): the secret guard must not fail closed but fall back to a warning. The guard exists to stop accidental or misguided mistakes, not to contain a malicious model. So `feb4efb0c` stays reverted, and v3.80.0 is unchanged. AFTER v3.80.0 publishes, and not before: make #516's Write/Edit give-up warn instead of deny, test first, as its own point-release item.
4. After the release: the M3 deletes (Q23/Q25), and the scratch sweep through `housekeeping --run scratch-sweep-apply` only.
5. Once 3.80.0 is installed, file the issue for the unused `PR_STATE_OPEN` constant in `core/gh_delete_routes.py`.
   - The fields are in `f2/n7-fields.json` in s2-g9 scratch.
   - Tonight the issue gate refuses the citation, because 3.79.0 has no such file.
   - The coordinator's ruling: don't remove the constant tonight.
6. After the release, file a neutral issue. The protected-file mention guard refused a script that only generates test strings in memory, so add a supported route for regex-equivalence testing. Keep the public text free of patterns. Coordinator, 07:56Z.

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
- Every sub-agent brief must say this: a hook refusal comes back to the coordinator. Never re-spell it, never build the refused text at run time, and never reach the same end by another tool. Coordinator ruling, 07:56Z on 2026-12-15, after a reviewer built a refused word at run time. The ruling also covers read-only scripts.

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
- #703 to #712: detached-HEAD wrapper coverage, error-hiding shadowing, budget checker, teardown re-wait, the kept branch not named, gitleaks provisioning, holder copies counted as holders, a timeout read as gone, log level, upgrade dispatch at the cap.
- #713: proving a foreign scratch clone held by a live read of its own remote.
- #714 to #719: re-check 1's not-blocking notes (refusal wording, an untested listing failure, the duplicated stale-ref helper, the G1 reason length, keep completion against a stale default, the hook's per-remote live read).

## Niggles to record

- A quoted-heredoc teamchat body naming the stash command was refused by the installed stash guard.
- A teamchat body naming the release line plus `merge --no-ff` was refused as a write to a protected file.
- A teamchat body naming a checkout cluster with `f` was refused by the installed force guard (fixed in `5dbe03136`).
- R-GIT-CHECKOUT-DISCARD over-refuses a checkout chained with other commands.
- `git -C <dir> commit -- <paths>` is refused as unplaceable.
- The installed v3.79 cleanup_after_merge deleted a branch in a probe repo while origin was rewound. Nothing was lost, and v3.80 refuses it.
- The pre-push hook skips its merge-commit check when the plan worktree has no venv.
- A builder wrote one block of a test fixture with a one-off Python rewrite instead of Edit/Write (disclosed; content reviewed).
- The re-check 1 report `recheck1-no-automatic-loss-4e1f131b3.md` was written with a shell redirect instead of Write (a slip against the Write-tool rule).
- A sub-agent left issue field files at the top of s2-g9's scratch instead of a session folder; reviewers left probe directories and one capture file next to their permitted probe folder. All are scratch and are swept.
- Two Writes to existing scratch filenames failed (the file had not been read), and the send chained after them went ahead on the old files. Lesson: always use new filenames for message bodies, and never chain a send onto a Write's result.
- Timing a coverage child by hand was refused by the write-protection guard: a `--cov=src/claude_code_hooks_daemon` argument was read as touching a protected file under that directory. I didn't respell it.
- An import-cost comparison loaded the old module from a file, skipping its package `__init__`, and overstated T3's cost. It was corrected the same hour. Lesson: compare imports through the same import path.
- A recursive search over tests was refused by the secret guard because a matched file has a secret-style name; it was narrowed, not worked around.
- The coord-evidence edit (`recheck-d1d3-cbf93fe45.md`, the R10 private-detail section) stays uncommitted by ruling, because the store's pre-commit hook needs gitleaks (#708).

## Evidence

Private evidence: repo `untracked/coord-evidence`, branch `evidence/secreview-664-r5`. Audit reports: `untracked/scratch/s-20261213T221121Z-437aabf5/audit-pass2.md` and `audit-pass3.md` in s2-g9. Reviewer reports are auto-saved under `/workspace/untracked/agent-reports/auto/`.
