# Plan 00671: the STUCK scratch entries, measured (Task 2.7)

Measurement asked for by the review of [ENTRY-CURSOR.md](ENTRY-CURSOR.md): are the entries
STUCK today larger than a CLI walk, or only larger than the daemon's budget? Read-only:
`bin/hooks-daemon scratch-sweep --json` reports only (`"dry_run": true`), run from the main
checkout on 2026-12-22. Line numbers are at `d072ee7a0`, in `src/claude_code_hooks_daemon/`.

## The budgets

| Caller                      | Deadline | Inode cap | Where set                                                                        |
| --------------------------- | -------- | --------- | -------------------------------------------------------------------------------- |
| CLI `scratch-sweep` default | 300 s    | 5,000,000 | `core/scratch_apply.py:40-41`; flags `daemon/cli.py:16719-16724`                 |
| Daemon automatic apply      | 5 s      | 100,000   | `core/scratch_apply.py:44-45`; passed at `core/branch_hygiene_runner.py:148-149` |
| `scratch retire`            | 300 s    | 5,000,000 | `core/scratch_retire.py:355-356`                                                 |

One `WalkBudget` (`core/scratch_walk.py:99-126`) is shared by every entry of one root
(`core/scratch_sweep.py:11-16`), built fresh per classification
(`core/scratch_apply.py:306-309`). The daemon's apply covers the main root only
(`include_worktrees=False`, `core/branch_hygiene_runner.py:150-151`).

## What is STUCK

Main root at the daemon budget (`--root untracked/scratch --budget-seconds 5 --max-inodes 100000`): 14 STUCK of 25, all "walk deadline reached". Nodes counted with
`timeout 25 find <entry> -xdev | wc -l`; none timed out. The last column is the main-root
report at the CLI budget, where every entry has `walk_complete: true`.

| Entry (under `untracked/scratch/`) | Limit hit (5 s / 100k) | Nodes  | CLI walks it whole |
| ---------------------------------- | ---------------------- | ------ | ------------------ |
| `843.json`                         | deadline               | 1      | yes                |
| `cr649`                            | deadline               | 53     | yes                |
| `f843`                             | deadline               | 7      | yes                |
| `g9`                               | deadline               | 23,496 | yes                |
| `hold.txt`                         | deadline               | 1      | yes                |
| `ra_review.py`                     | deadline               | 1      | yes                |
| `review-3804`                      | deadline               | 2      | yes                |
| `rv-s2g9-review`                   | deadline               | 222    | yes                |
| `rv753.txt`                        | deadline               | 1      | yes                |
| `rv899_probe.py`                   | deadline               | 1      | yes                |
| `rv899_probe2.py`                  | deadline               | 1      | yes                |
| `rv899old`                         | deadline               | 6      | yes                |
| `s-<older session>`                | deadline               | 3,203  | yes                |
| `safety-812`                       | deadline               | 140    | yes                |

None of these is large. They are starved: the walk goes in descending name order, and the
first entry, the live session directory `s-<current session>` (103,257 nodes, LIVE, not
in the table), spends the shared 5 s before any sibling is reached; 13 of the 14 were
walked 0 nodes. At 10 s, 12 are STUCK; at 20 s and 40 s with the 100k cap, one is
(`safety-812`, "inode cap of 100000 reached", after 72,421 nodes of the session
directory). A dry run does not move the root cursor, so a real apply would rotate the
start; the starvation still repeats whenever a large entry comes first.

At the CLI budget over every root (one whole run, `timeout 600`, exit 0): 66 roots (the
main root and 65 linked worktrees), 584 entries, every root `complete: true`, no entry
with `walk_complete: false`. Its 26 STUCK entries are all non-budget: 18 session
directories ("a container whose children are the entries"), 6 refused git configs
(`core.hookspath`, `commit.gpgsign`, `url.*.insteadof`), 1 `.git` with no HEAD, 1 failed
ref listing. Neither a
cursor nor CLI routing changes those.

## Issue #1039

5 comments. No scratch STUCK data: 0 mentions of STUCK, scratch or inode cap. Its counts
are branch-delete proofs only: 5 of 20 refused for time; 12 of 14, of which 11 finish run
alone and 1 does not.

## Which design the data supports

Routing to the CLI. Every STUCK entry found here that is stuck on a budget is stuck on the
daemon's 5 s deadline, and the largest of them has 23,496 nodes, under a quarter of the
daemon's own inode cap and far under the CLI's 5,000,000. The CLI budget walked all 584
entries of 66 roots whole. No entry in this project needs more than one CLI walk, so a
cursor inside an entry has no case to serve here, and it would bring the 13 red tests and
the final-proof cost of ENTRY-CURSOR.md for nothing. The data instead points at the
shared deadline: one large live entry starves its small siblings. Naming the CLI route in
the daemon's STUCK report, and keeping the root cursor's rotation, cover what was seen.
A cursor stays a fallback for an entry above the CLI budget, which this project does not
have.
