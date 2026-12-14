# Seat .4 handoff — Plan 00665 branch hygiene, batch 2 for v3.80.0

This is a restart handoff for the worker seat `claude-code-hooks-daemon.4`. Keep it current until v3.80.0 publishes. Private detail stays in the evidence store; this file stays neutral.

The owner's rulings for the night (2026-12-14): branch hygiene must be fully solved in this release, and correctness comes before the deadline. The seat runs unattended. Nobody asks the owner anything live; anything that needs a human goes on the morning list. On a failure, fix it and re-check; never ship around a failed check. Every stage is reported to the coordinator.

## Branches and SHAs

| Ref                            | Role                                                                  | State                                                                         |
| ------------------------------ | --------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `fix/s2-create-undo-ssh-proof` | the ONE hand-over branch for .2                                       | pushed; worktree `untracked/worktrees/s2-g9`                                  |
| `2df7c1dfc`                    | batch-1 hand-over SHA                                                 | re-checked: re-check 1 FAIL (loss), re-check 2 FAIL, audit pass 3 NOT READY   |
| `6679bd763`                    | an empty probe commit from a reviewer incident                        | left in history by ruling; no rewrite                                         |
| `e92c290be` .. `5d1ffa989`     | batch 2 (every finding from the three checks above, plus .2's review) | pushed                                                                        |
| `origin/feat`                  | the incident branch at `6679bd763`                                    | owner approval Q25; deleted through the approved route after v3.80.0 installs |

Batch 2's commits so far: `e92c290be` (one cached live read per run), `dba4740a1` (reaper judges against the live tip; hook-time single read), `07df749bc` (park-carried counts as open; more force-reset shapes; detached rebase and pull), `61c722766` (release notes 166-168 and the contradictions), `a913fbafc` (ledger and config rulings, notes 162 and 165), `2c61f944d` (no advice names a refused command), `e7d6f4c85` (one read per CLI run), `5d1ffa989` (teamchat verify names the team).

## In flight

1. A builder is fixing the independent review of `2df7c1dfc..e7d6f4c85` (CHANGES-REQUIRED):
   - two loss bypasses of the force-reset refusal (`worktree add -fB`, a forced fetch into `heads/<x>`). The coordinator ruled to fix the class: one shared git-style ref resolver at every guard, and grouped short flags read as letter sets;
   - the ledger hygiene "merged" check moves to the live read. A gone entry stays report-only and keeps counting, per ruling C2-a;
   - under `branches.default: auto`, the live HEAD wins;
   - nits, and two doc and naming nits on `5d1ffa989`.
2. The unit suite on `e7d6f4c85`, in chunks: green so far, apart from the known environmental `test_project_containment` polluter pair.

## Next

1. When the builder lands: re-run the touched areas, then have an independent reviewer check the new delta.
2. Then send ONE SHA with a change map since `2df7c1dfc` to the coordinator and .2. List `6679bd763` as "empty probe commit, left in history by ruling".
3. On that SHA: re-checks 1 (work loss) and 2 (rulings compliance), audit pass 4, and .2's shard run.

## Reviewer probe rules (binding after the 16:30Z incident)

- No `cd` at all. Use absolute paths and `git -C`.
- Put `GIT_CEILING_DIRECTORIES=<probe root>` on every git call.
- Run `git init` first. Before each block, check that `rev-parse --show-toplevel` prints the probe path.
- No `git config`; set identity with `-c`. No network URL and no `gh`. Use `&&` chains only.
- Never touch `/workspace` or any of its worktrees.

## Commit tip

`git -C <dir> commit -- <paths>` is refused (R-SECRET-BASH-MENTION, false positive). Commit from the worktree root with plain `git commit -m ... -- <relative paths>`.

## Follow-up issues filed today

- #694, #695, #696, #697 and #698: audit items 3-4, 3-5, 3-6, 3-8 and 3-11.
- #699: the safe-mode handler accepts a `set -e` prelude on a `cd` chain.
- #700: a reference-transaction hook as the structural answer to command-spelling guards.
- #690, #691 and #692: secret-guard known limits, with detail in the evidence store.
- The Known Limits line for #694 to #698 goes in .2's docs-only merge.

## Niggles to record

- A quoted-heredoc teamchat body naming the stash command was refused by the installed stash guard.
- A teamchat body naming the release line plus `merge --no-ff` was refused as a write to a protected file.
- R-GIT-CHECKOUT-DISCARD over-refuses a `checkout -b` chain.
- `git -C <dir> commit -- <paths>` is refused as unplaceable.
- The installed v3.79 cleanup_after_merge deleted a branch in a probe repo while origin was rewound. Nothing was lost, and v3.80 refuses it.

## Evidence

Private evidence: repo `untracked/coord-evidence`, branch `evidence/secreview-664-r5`. Audit reports: `untracked/scratch/s-20261213T221121Z-437aabf5/audit-pass2.md` and `audit-pass3.md` in s2-g9. Reviewer reports are auto-saved under `/workspace/untracked/agent-reports/auto/`.
