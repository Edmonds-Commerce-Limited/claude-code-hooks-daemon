# Worktrees the first v3.81.0 cleanup run removed

The automatic run after the restart on v3.81.0, 2026-12-24, 15:12Z to 15:18Z. All nine lay in the agent worktree
directory. "In main" was checked again by hand with `git merge-base --is-ancestor <tip> origin/main` (c99525cd9).

| Worktree       | Branch           | Tip            | Proof   | Pin  |
| -------------- | ---------------- | -------------- | ------- | ---- |
| agent-a49c767f | detached         | `7b4eee42608d` | in main | none |
| agent-a4f0d445 | detached         | `88a11d7a9da0` | in main | none |
| agent-a7b86f63 | detached         | `1bd88cbef523` | in main | none |
| agent-a88940d9 | detached         | `80405ba61819` | in main | none |
| agent-a99f76a4 | detached         | `205077e53eed` | in main | none |
| agent-acea8d6e | detached         | `11f24c52f8a2` | in main | none |
| agent-ad475b29 | detached         | `0f586a7d16b2` | in main | none |
| agent-ad72981c | `release/3.81.0` | `570e5862e5fa` | in main | none |
| agent-aee66dc1 | detached         | `4601303c8b1c` | in main | none |

The run also deleted three merged branches: `docs/worktree-location-rules`, `fix/3.80.18-done-worktree-reap` and
`release/3.81.0`.

## Was a commit held only by a removed worktree?

- The reaper pins every commit that only the worktree's HEAD reflog holds under `refs/reaped/` before it removes the
  worktree. There is no ref under `refs/reaped/`, so it found none.
- `git fsck --dangling` after the ninth removal listed 16 dangling commits, and the same 16 after the run had ended.
  The newest is of 2026-12-21; seven are dropped stashes (`WIP on ...`).
- What this does not prove: there is no such list from before the run, so an older commit held only by one of these
  reflogs would be among the 16. The missing pins speak against it.

## Later the same day

The next automatic run removed `agent-ab9fb647` (tip `56fd0e514e98`, in main, no pin). The worktrees below were
removed one at a time with `worktree-reap --reap --whole --only <path>`, which itself skips one with a process, an
open file or a write in the last 60 minutes. All were detached. No pin was made. After each removal every commit of
its reflog was still held by a ref, where one had held it before.

| Worktree                | Tip            | Proof   | Pin  |
| ----------------------- | -------------- | ------- | ---- |
| 478-pattern             | `af14a5a094f8` | in main | none |
| 799-footprint           | `17b2115459ca` | in main | none |
| a1-merged-delete-report | `b71f18d67c05` | in main | none |
| fix-1050                | `a362edc414f1` | in main | none |
| fix-516                 | `2f78b5d44581` | in main | none |
| fix-728                 | `96d0457227fa` | in main | none |
| fix-739                 | `de7abd429ebc` | in main | none |
| fix-751                 | `f472bfb056c1` | in main | none |
| fix-760                 | `b8b1661cf0ea` | in main | none |
| fix-780                 | `cd645d0e81c6` | in main | none |
| fix-784                 | `9a863ff4ba05` | in main | none |
| fix-790                 | `9d84e32fea20` | in main | none |
| fix-791                 | `e68cba4a1546` | in main | none |
| fix-793                 | `123fc2ea175a` | in main | none |
| fix-797                 | `af51702c9461` | in main | none |
| fix-816                 | `961380d379db` | in main | none |
| fix-821                 | `be6a6e0bd673` | in main | none |
| fix-868-869             | `20dfee55ee90` | in main | none |
| fix-895                 | `6605314209b3` | in main | none |
| fix-cherry              | `c462462fe1de` | in main | none |
| fix-routes              | `5227533288a3` | in main | none |
| fix-sides               | `a1ad04cd464a` | in main | none |
| guard-certain-roots     | `24c71a0deb59` | in main | none |
| plan-00649-build        | `8768f408d0b5` | in main | none |
| plan-00653-ci-batching  | `ae98d6960df6` | in main | none |
| plan-00671              | `3ae0212b8363` | in main | none |
| release-3.80.16         | `115e0583cd76` | in main | none |
| release-3.80.9          | `d7914d9dac31` | in main | none |
| release-practice        | `a9638d5b8629` | in main | none |
| s2-gql                  | `10a085b00092` | in main | none |
| s2-group-c              | `ab35f5f269df` | in main | none |
| s2-group-d              | `8688619eb39c` | in main | none |

Kept by the command:

- `guard-certain-roots-r2`: scratch entry holds a .git: impl7
- `guard-read-root-resolution`: scratch entry holds a .git: sr-676-run
- `plugin-system-design`: scratch entry holds a .git: s-20261213T0320Z-phase1r2
- `relay-direct`: scratch entry holds a .git: hs3-design
- `s2-accept`: scratch entry holds a .git: rewalk
- `s2-c8`: scratch entry holds a .git: accept
- `s2-misc`: removal failed after its scratch was moved (23 entries moved)

What was left of `s2-misc` (tip `b3e49801d51f`, in main) was a part of its `.venv` and one tracked file, byte-identical
to the tip. That folder was deleted by hand. git still lists the worktree as prunable: `worktree-prune` spares it, as it
may be live on the other side.

## The repositories inside the six kept worktrees

None is a clone of this repository. Checked for each: every commit object in its store, reachable or not, so branches,
reflogs and stashes are covered; the comparison is with every commit on GitHub's branches and tags. No commit is shared,
so `git cherry` has nothing to compare. No repository was unreadable.

| Worktree                     | Repositories | Commits | What they are                                         | Verdict         |
| ---------------------------- | ------------ | ------- | ----------------------------------------------------- | --------------- |
| `guard-certain-roots-r2`     | 79           | 0       | empty `git init` test projects                        | nothing to keep |
| `guard-read-root-resolution` | 9            | 0       | empty `git init` test projects                        | nothing to keep |
| `plugin-system-design`       | 3            | 3       | one-commit snapshots of this repository, for a timing | nothing to keep |
| `relay-direct`               | 18           | 0       | empty `git init` test projects                        | nothing to keep |
| `s2-accept`                  | 60           | 186     | small fixtures (`root`, `merged-one`, `foreign root`) | nothing to keep |
| `s2-c8`                      | 33           | 105     | small fixtures (`base`, `feat 1`, `work agent-...`)   | nothing to keep |

- The three snapshots hold about 9,100 file versions each. All are on GitHub but two, both made for the timing: a line
  `BENCH_STAGED = True` in `version.py` and a three-line `web/sample.ts`.
- The verdict is about the repositories. Beside them lie test outputs, review diffs and a few notes. Three notes were
  looked up by content: `relay-direct/hs3/measurements.md` is in git; `s2-c8/acceptance-report.md` (a walk of
  Plan 00665 against an earlier tip) and `s2-c8/a3b-handoff.md` are not. The diffs were not looked up.

## The repositories are deleted

All 202 repositories in the six worktrees were deleted by hand, as 194 outermost folders: 58 in
`guard-read-root-resolution`, `plugin-system-design`, `relay-direct` and `s2-c8`, and 136 in `s2-accept` and
`guard-certain-roots-r2`. Only the repositories were deleted; the outputs and diffs beside them are left to the reaper.

Notes kept first:

- `s2-c8/acceptance-report.md` and `s2-c8/a3b-handoff.md` are in `subagent-reports/` here, byte-identical.
- The reports and probes of `s2-accept` and `guard-certain-roots-r2` are filed privately, byte-identical, before the
  deletion.

The deletion counts as a write, so the reaper keeps each of the six until 60 quiet minutes have passed.

## The six are reaped

16:48Z to 16:51Z, one at a time with `worktree-reap --reap --whole --only <path>`, no test running. Proof for each:
the tip is in origin/main (c99525cd9). There is still no ref under `refs/reaped/`.

| Worktree                     | Tip            | Scratch entries moved |
| ---------------------------- | -------------- | --------------------- |
| `guard-certain-roots-r2`     | `86f5c0f28ec4` | 12                    |
| `guard-read-root-resolution` | `fc53c32d73a3` | 8                     |
| `plugin-system-design`       | `b4a1b2232521` | 5                     |
| `relay-direct`               | `6c1e23389412` | 7                     |
| `s2-accept`                  | `5180f41d9ca2` | 49                    |
| `s2-c8`                      | `4399418d3ad6` | 16                    |

The moved entries lie in `untracked/scratch/ttl-24h/` and are removed from 2026-12-25T16:48Z on.
