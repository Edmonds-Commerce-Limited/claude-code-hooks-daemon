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

## Can a held session skip its whole-entry walk? (Task 2.7 (c), a FOLLOW-UP, not built)

Status: a follow-up, not built. Consequence that stands whether or not it is built: under
the #608 rule an unwalked entry defers every git-holding actionable row of its root. The
live session folder exceeds 25% of the 5 s budget, so it is always capped in the daemon
pass, and git-holding siblings are deferred in EVERY daemon pass. That was already true
before, when it consumed the whole deadline, so nothing gets worse. But the daemon pass
will never clear git-holding entries while that session is large; only the CLI sweep
(`bin/hooks-daemon scratch-sweep`) will. (c) would not change that, because a skipped walk
is equally unwalked. The deferral reason now names the CLI sweep.

Line numbers are at `a3e212893`, in `src/claude_code_hooks_daemon/core/`.

**Verdict.** Possible, in a narrow form, and it needs no cursor. A session directory the
sweep already knows is LIVE does not need its 100k-node walk to get its LIVE row; what the
walk would add is its git pointers, and without them the cost is deferral, never a delete.

### Where the verdict is decided

- `_judge_entry` walks first (`scratch_sweep.py:1259`), then reads liveness
  (`:1271-1278`) and only then judges (`:1297`). The liveness call needs the entry path,
  its root ctime, the birth time and `LivenessInputs`, all known before the walk. The walk
  feeds it one value, `idle_seconds` (`hold_idle`, `:1270`), which only releases a hold
  from a FINISHED background command (`scratch_liveness.py:1398-1402`); `None` holds, so a
  pre-walk read with `None` is conservative.
- `judge` puts liveness first: `if liveness: return LIVE` (`scratch_verdict.py:452-453`),
  before age, walk completeness or anything else. The walk cannot change a LIVE row's
  verdict. The second LIVE source, within the TTL (`:454-475`), uses the entry's newest
  activity, `max(newest_mtime, root_ctime)` (`scratch_clock.py:53`), which only grows as the
  walk goes: a recent root ctime alone proves it.
- What makes a session's CHILDREN held is already walk-free: `_container_holds`
  (`scratch_sweep.py:1032-1072`) calls `session_hold_reasons` (`scratch_liveness.py:1304-1331`),
  which reads only cwds, background commands and process texts. It runs after the walks
  (`:666`) but does not use them.
- The walk's other output is `_entry_pointers` (`scratch_sweep.py:841-884`). An entry not
  walked to the end yields `_Pointers(unwalked=True)` (`:851`), which
  `_with_dependencies` turns into the #608 deferral: each sibling that holds git data and
  is actionable becomes STUCK "not judged" (`:942-970`), and the session's own
  children inherit it (`:661-663`).

### What changes

In `_judge_entry`, for a directory session name, read `entry_liveness(..., idle_seconds=None)`
and the root-ctime age before the walk. When either holds, build the LIVE row from that and
return `_Pointers(unwalked=True)` without spending budget. Scope it to the daemon pass
(`entry_share` set): `scratch retire` walks its priority session on budgets of its own for
its pointers (#975, #1051), and the CLI has the time. The session's children are still
walked by the sub-run (`:679`), so the walk of the whole entry is the part saved.

### Risk

- A pointer inside the held session that leads into a sibling no longer marks the sibling
  PROTECTED. Every target of such a pointer holds git data by construction
  (`_GIT_DATA_NAMES`, `:770-772`), so the sibling is deferred STUCK instead. Safe, but less
  precise: git-holding siblings stay STUCK for as long as the session is held and
  unwalked, though the CLI sweep still judges them.
- The session's children inherit the deferral; they are held by the container anyway.
- The row loses its node, file and byte counts and its `ttl_hold`. The report would show
  zeros for a LIVE session, and pressure mode reads `ttl_hold` only for entries it may
  pack, which a session directory never is (`_held_if_session`, `:1146-1167`).
- The within-TTL tier must use a lower bound only: an entry old by root ctime but with a
  recent file deep inside is still found young by the walk, so the pre-walk test may say
  "young" but never "due".

### Proposed red tests (`tests/unit/core/test_scratch_held_session_skip_00671.py`)

1. A session directory with a process cwd at it, first in the rotation, with many files,
   at the daemon budget: its row is LIVE and the scandir seam is never called on it.
2. The same pass judges a non-git sibling DISPOSABLE, and a git-holding sibling STUCK with
   the "not walked to the end" reason.
3. A `.git` file inside the held session that points into a sibling: the sibling is never
   DISPOSABLE (the safety case).
4. A session with no hold is still walked in full.
5. With no `entry_share` (CLI, retire) a held session is walked as today.
