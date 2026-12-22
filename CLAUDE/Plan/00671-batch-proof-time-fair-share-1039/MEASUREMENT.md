# Plan 00671 measurement: how proof time is spread across a batch

Task 1.1, taken on the reviewed build (`eb794f85d`: the plain not-merged check, saved
holder-check records and resume, and delete-branch slices). The question: with a time
budget small enough that a batch needs more than one slice, where does the time go, how
many slices does it take, and does any branch end refused for time alone?

## Method

A throwaway fixture repository (a bare origin, a clone and synthetic branch names), built
with the helpers of `tests/unit/core/test_branch_delete_decision.py` (`World`, `git`). It
holds 18 batch branches and 39 admitted holders (30 holder branches and 8 topic branches,
all pushed, plus `main`; the 30 holder branches each edit `shared.txt`):

| Class                | Branches | Shape                                                                                                                                     |
| -------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Rebuilt-merge chain  | 8        | `ci/chain-Na` merges one topic into an older main; `ci/chain-Nb` merges a second into `chain-Na`. Main later lands both topics. 4 chains. |
| Plain superseded     | 5        | One commit, cherry-picked onto main (patch-equivalent on the default).                                                                    |
| Not merged, new path | 3        | One unique commit editing a file no holder ever touched (`nm-new-N`).                                                                     |
| Not merged, shared   | 2        | One unique commit editing `shared.txt`, which every holder touched, held nowhere (`nm-shared-N`).                                         |

The driver calls `decide_deletions` (LOCAL scope, `budget=` set small, real clock) the
way `delete_branches(until_judged=True)` does: it repeats slices inside `proof_run()` and
stops when a slice cut nothing or recorded no new holder check (the rule in
`daemon/branch_safety.py::_classify_in_slices`). It never ran the delete-branch CLI. Counting
wraps `_decide_one` (wall time per branch), `_search_holders` (outcome, holders admitted)
and `_cherry` (one call is one holder check). A branch is "judged" in the first slice whose
refusal is neither "not yet judged" nor "time budget". Cold means the record file was
deleted first; warm means the finished cold run's records were present. The reference run
is one slice with a 1000 s budget. The default slice budget is
`Timeout.CHAIN_DEADLINE_DEFAULT` (20 s); the budgets here (0.3 to 2 s) are small on
purpose, so this 18-branch batch behaves like a much larger one at 20 s. Wall times are
noisy on this machine (system time dominates; the same run varied up to 30 percent, and
one early run took 3.5 s), so the tables give ranges and one sample.

## Where the time goes (reference run, cold, one slice)

Total 2.1 to 2.2 s over four runs. Per branch (`wall` in seconds, from one run):

| Class                | Wall per branch | Holder checks | Verdict                               |
| -------------------- | --------------- | ------------- | ------------------------------------- |
| Rebuilt-merge chain  | 0.04 to 0.07    | 0             | delete, superseded (rebuilt; no walk) |
| Plain superseded     | 0.00 to 0.01    | 0             | delete, proven by the default         |
| Not merged, new path | 0.06            | 0             | refused: not merged (plain)           |
| Not merged, shared   | 0.45            | 39 each       | refused: not merged                   |

Two branches, 11 percent of the batch, take 0.9 s of the 2.2 s (about 40 percent) and all
78 of the in-batch holder checks (about 11 ms each). The in-run holder wording pass then
runs 34 more holder checks (113 recorded in all). Everything else is a fixed per-branch
cost of 0.04 to 0.07 s (about 1 s for the batch) that records nothing.

## Slices: cold, by budget

Each row is one cold run to the end of the loop, branches 18, same fixture.

| Budget | Runs | Outcome                                                                                                            |
| ------ | ---- | ------------------------------------------------------------------------------------------------------------------ |
| 0.3 s  | 2    | Stalled in both: slice 1 recorded 0 checks, the loop ended, 8 and 9 branches refused for time.                     |
| 0.5 s  | 3    | Stalled in all three: 0 checks recorded, 4, 5 and 6 branches refused for time.                                     |
| 0.8 s  | 3    | Finished in 9 slices (7.7 s) and in 23 slices (19.6 s); stalled once with 6 refused for time.                      |
| 1.0 s  | 3    | Finished in 3 slices (3.2 s) twice; stalled once after 3 slices (checks recorded 7, 1, 0) with 2 refused for time. |
| 2.0 s  | 2    | One slice, 2.0 to 2.1 s, all judged.                                                                               |

A stalled run is the loop's stop rule meeting a budget smaller than the fixed per-branch
cost: the branches before the shared-path ones use the slice up, a slice records nothing,
and the loop ends with branches unjudged. The branches left are the ones last in name order
(`nm-new-*`, `nm-shared-*`, sometimes `sup-*`), whatever their cost.

## Per branch: cold 0.8 s with 23 slices, and the warm run

Cold at 0.8 s took 23 slices (0.83 to 0.89 s each, 19.6 s) against 2.2 s in one slice. The
warm run then took one 0.83 s slice. Wall is the reference run's and the warm run's per
branch; slice is the one that judged it; checks are holder checks run in the cold slices
and in the warm slice (of 39 admitted).

| Branch             | Wall ref | Wall warm | Slice judged | Verdict                   | Checks cold | Checks warm |
| ------------------ | -------- | --------- | ------------ | ------------------------- | ----------- | ----------- |
| `ci/chain-0a`      | 0.05     | 0.04      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-0b`      | 0.07     | 0.06      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-1a`      | 0.05     | 0.04      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-1b`      | 0.06     | 0.06      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-2a`      | 0.05     | 0.04      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-2b`      | 0.06     | 0.06      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-3a`      | 0.04     | 0.04      | 1            | delete, superseded        | 0           | 0           |
| `ci/chain-3b`      | 0.06     | 0.06      | 1            | delete, superseded        | 0           | 0           |
| `nm-new-0`         | 0.06     | 0.06      | 1            | refused, plain not merged | 0           | 0           |
| `nm-new-1`         | 0.06     | 0.06      | 1            | refused, plain not merged | 0           | 0           |
| `nm-new-2`         | 0.06     | 0.06      | 1            | refused, plain not merged | 0           | 0           |
| `nm-shared-0`      | 0.46     | 0.06      | 20           | refused, not merged       | 45          | 0           |
| `nm-shared-1`      | 0.45     | 0.06      | 21           | refused, not merged       | 47          | 0           |
| `sup-0` to `sup-3` | 0.00     | 0.00      | 1            | delete, default           | 0           | 0           |
| `sup-4`            | 0.08     | 0.08      | 3            | delete, superseded        | 21          | 1           |

Warm, holder checks skipped: 78 of 78 for the two shared-path branches (39 each), and
`sup-4` ran 1 of its 39. Warm total 0.8 to 1.3 s in one slice (0.83, 1.04 and 1.32 s in
three runs): the records spare the holder walk, but the fixed per-branch cost, about 1 s
here, is paid again, because nothing records a rebuilt-merge, a plain-no or a default
proof.

## What it shows

- **No branch ends refused only for time once the slices finish, when the budget is above
  the fixed cost.** All completed runs (0.8 s: 2 of 3, 1.0 s: 2 of 3, 2.0 s: 2 of 2)
  ended with every branch judged. Below it, the loop's stop rule (no new record in a
  slice) ends the run with branches refused for time, 0.3 s: 2 of 2, 0.5 s: 3 of 3,
  0.8 s: 1 of 3, 1.0 s: 1 of 3. So the property depends on the slice budget exceeding the
  batch's non-resumable work. At the real 20 s budget this fixture is far above that, but
  a batch whose fixed cost (about 0.06 s a branch here, and more on a real repository)
  passes the slice budget would stall the same way. The two client re-runs in #1039 refused 5 of 20 and 12 of 14.
- **Plain not-merged branches are refused early in cost, not in order.** Each took 0.06 s
  and 0 holder checks, cold and warm, in every run that reached them. But the order is
  progress, then name, and the plain-no and rebuilt branches have no recorded progress, so
  `nm-new-*` is judged after `ci/*` and before `sup-*`. At 0.3 and 0.5 s all three were
  refused for time although they cost 0.06 s each. The shared-path "not merged" branches
  are not early at all: they walk all 39 holders (0.45 s each, about 7 times a plain-no) before
  the answer is "not merged". The plain-no check covers only a commit whose paths no holder
  touched.
- **Fair share does not happen inside a slice.** In a cold 1.0 s run, slice 1 spent its
  holder checks on `nm-shared-0` (38 of 39, then cut) and gave `nm-shared-1` none; slice 2
  gave `nm-shared-1` 36 and `nm-shared-0` none. Two such branches cost 3 slices and 3.2 s
  against 2.2 s in one. Each cut loses the check in flight: `nm-shared-0` ran 45 checks
  and `nm-shared-1` 47 against 39 admitted, 14 checks repeated.
- **Total cost of slicing is large when slices are small.** 23 slices cost 19.6 s against
  2.2 s: each slice re-pays the fixed cost of about 0.8 s, and records only 1 to 15 checks.
- **A default proof can become a holder walk under pressure.** `sup-4` is proven by the
  default in an unpressured run (0.00 s). In the cold 0.8 s run its default proof was cut,
  and it was judged in slice 3 as "superseded" after 21 holder checks.

## Reproducing

Build the fixture as in Method with `World` and the `git` helper; wrap the three functions
named there; drive `decide_deletions(..., budget=B)` inside `proof_run()` and stop as
`_classify_in_slices` does. The script is not tracked, since no test uses it.

## Fixed cost profile

Task 2.4a, step 1. The same 18-branch fixture (rebuilt by
`tests/unit/core/batch_fixture_1039.py`), one `decide_deletions` call at a zero holder
budget, so only the non-resumable cost is left (0.43 s, one sample; every branch is cut,
0 holder checks, 0 recorded). Wrapped per git subcommand and per helper:

| Part                                                       | Time (s) | Share | Calls |
| ---------------------------------------------------------- | -------- | ----- | ----- |
| `git for-each-ref --contains` (per-branch holder ancestry) | 0.147    | 34%   | 17    |
| `git merge-base --is-ancestor` (per-branch default proof)  | 0.105    | 25%   | 18    |
| `ls-remote` (once a run, in `LazyRemoteRefs`)              | 0.019    | 4%    | 1     |
| tracking-ref snapshot (`_refs`, the one `for-each-ref`)    | 0.008    | 2%    | 1     |
| `git remote` / `git worktree list` (`_checkouts`)          | 0.008    | 2%    | 2     |
| git version probe (`functools.cache`, once per process)    | 0.005    | 1%    | 1     |
| never-candidate scan (`never_a_candidate`)                 | 0.001    | 0.2%  | 18    |
| the rest (record load, `rev-list`, sorting, Python)        | 0.14     | 33%   | -     |

The parts a run can share are small: the `ls-remote` is already made once a run by the
CLI, the tracking snapshot is 2%, the version probe is cached and the never scan is
nothing. The cost is per branch (ancestry and holder-ancestry git calls, about 59%),
which no staleness-safe snapshot removes. The larger cost is elsewhere.

`delete_branches` classifies one branch at a time, and `_local_decision` calls
`decide_deletions` over the WHOLE batch for each and keeps `[name]`. One slice of the CLI
path is therefore N decisions of N branches. Measured on this fixture, one slice with no
cut took 26.6 s cold (25.1 s warm, records saved): 18 calls of `decide_deletions`
(25.8 s), 504 `_containing` and 684 `_is_ancestor` calls, against 3.3 s for one batch
decision. That quadratic cost is what a 20 s budget meets first, well before the 0.43 s
fixed cost above. So the reuse built for this task is the per-slice batch decision (one
`decide_deletions` per slice, shared by the classify calls of that slice) as well as the
tracking snapshot and listing across slices.
