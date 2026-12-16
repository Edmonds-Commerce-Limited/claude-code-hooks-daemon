# Hot spot 3: the secret-file guard on Bash (recorded finding)

Plan 00658 Phase 1 ranked `block-secret-file-read` the slowest handler on a Bash event, at 4.72 ms of CPU under
cProfile. This is the follow-up profile: where that time goes, and whether a cheap fix exists. It was measured in
process against the live `/workspace` configuration (6 effective protected patterns, link index held for
`/workspace`, 36,127 directories under the checkout), on a host at load 18 to 38.

## Result

500 realistic allowed Bash payloads through the guard's `matches` path:

| Set                                                       | n   | p50 ms | p95 ms | mean ms |
| --------------------------------------------------------- | --- | ------ | ------ | ------- |
| All payloads                                              | 500 | 2.4    | 18.7   | 21.5    |
| Plain commands (no recursive search)                      | 478 | 2.2    | 9.6    | 3.5     |
| Recursive search (`find .`, `grep -r`), reaching the scan | 22  | 457    | 537    | 482     |

- **The 4.72 ms figure is inflated** about 2 times by cProfile's own overhead and by host load. Uninstrumented, a plain
  Bash command costs about 2.2 ms at p50.
- **A plain command has no single hot spot.** `find_protected_mention_detail` is about 2.2 ms of it, spread over
  per-token realpath and glob checks (about 21 `lstat` calls per command).
- **The cost that matters is the link scan.** A command that searches recursively from the checkout (`find .`,
  `grep -r .`) reaches `link_index.link_scan_for`, which re-checks the link index over every directory: about 37,957
  `lstat` calls over 36,127 directories, about 410 ms per call. That is 89% of such a call, and 77% of the guard's
  whole time over the burst, from 4% of the events.

## Fixes prototyped (verdicts unchanged on every payload)

| Prototype                                                           | Saving                                      |
| ------------------------------------------------------------------- | ------------------------------------------- |
| P1: run the existing literal screen before the per-token glob match | 0.2 to 0.3 ms per plain command (8 to 11%)  |
| P2: check each stored directory listing once per scan               | 8% on a `find .` (408.5 to 385.1 ms at p50) |

P1 was checked for equivalence over 7,450 calls on 429 distinct tokens: 0 mismatches.

Neither is worth a change on its own. The saving that would matter is the link scan's, and a constant-factor trim
does not reach it: the scan is linear in the number of directories under the checkout, and this checkout carries
worktrees and scratch under `untracked/`.

## Risk

The link scan runs under the guard's 2 s verify deadline. At about 0.4 to 0.5 s here, a host under heavier load or a
larger tree could pass that deadline and deny an innocent `find .`. This is a correctness risk, not only a cost.

## Candidate follow-up (not started)

Make the link scan's cost independent of tree size on a warm index: re-verify only directories whose `st_mtime_ns`
changed since the index was built (a new symlink changes its parent directory's mtime), or prune trees the project
already declares as not project code. Either needs its own test-first change and an independent review, under
Task 2.8 of this plan.
