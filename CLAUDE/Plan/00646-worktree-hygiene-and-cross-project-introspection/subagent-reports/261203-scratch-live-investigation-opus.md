# Scratch LIVE investigation (Plan 00646, relates to Plan 00627)

Read-only. Evidence: `bin/hooks-daemon scratch-sweep --json` dry run at 2026-12-03 16:38Z,
saved beside this file as `sweep.json`; `du`; `/proc` scan; `untracked/background-processes.jsonl`.

Where this file is: Plan 00646 exists only in three worktree branches
(`claude-md-progressive-disclosure-design`, `secret-guard-glob-under-cap`,
`worktree-plan-coordinator-release-approval`), not in the main checkout, and a sub-agent may
not write into another checkout. Move it to `CLAUDE/Plan/00646-.../subagent-reports/` on the
owning branch.

## Headline

- Real usage is **about 3.97 GB and 31,300 directories**, not 7.7 GB / 58,700. The cap figures
  count the session directory twice (cause 2).
- Of that, **3.72 GB / 27,408 dirs sits in a single session directory,
  the coordinator's session directory under the scratch root**. This is the coordinator session, which has
  been running for 8 days, and every sub-agent writes into it because they share its session id.
  Its 1,009 children are the "1,014 entries".
- **848 of those children are past their TTL (3.57 GB, 24,900 dirs).** They are LIVE only because of
  stale background-command records (cause 1). Without that hold, 753 would be UNCERTAIN, 60
  DISPOSABLE, 6 PROTECTED and 1 STUCK, and all of the UNCERTAIN and DISPOSABLE ones are
  archivable and restorable.
- No process has its working directory in scratch (checked every `/proc/*/cwd`). Nothing is
  actually in use.

## Root causes, ranked by bytes held

### 1. Background-process records are a permanent audit log, read as "running now" (DAEMON BUG): 848 entries, 3.57 GB, 24,900 dirs

- Writer: `src/claude_code_hooks_daemon/handlers/post_tool_use/background_process_tracker.py:165-184`
  and `:379-388`. Each record is `{command, session_id, run_in_background}`, with **no pid, no
  start time and no exit marker**. The file is never pruned when the process ends. It is only
  truncated to the last 200 lines (`_MAX_STATE_LINES`, `:59`). This session's file holds 200 lines,
  196 of them from session `897a829a`, and 116 of those name the session directory.
- Reader: `core/scratch_liveness.py:252-257` (entry-level). It treats any command that contains the
  entry's path as a substring as LIVE.
- Amplifier: `core/scratch_sweep.py:646-650` (`_container_holds`). The needle is the *session
  directory* path. Any background command that touches *any* file in the session directory (for
  example `... > <session dir>/w308.txt`) contains that prefix, so it pins **all 1,009
  children**. `_carried_down` (`:664-673`) then overrules every actionable child to LIVE. This
  accounts for 930 of the 1,002 LIVE children.
- Apply-time recheck has the same defect: `core/scratch_archive_facts.py:36-56` (`entry_in_use`).
- Side effect: substring matching also lets `rv-p625` match commands that name `rv-p625b`.
- Fix (TDD; keeps no-loss, because it only *narrows* a LIVE hold to processes that truly exist):
  1. The tracker records `pid`/`pgid` (from the Bash tool response or the harness task id) and
     `started_at`.
  2. Liveness counts a record only while its pid or process group is alive in `/proc`, and its
     start time matches the process start time so a reused pid is not mistaken for the original.
     A record without a pid (every legacy line) counts only when it is younger than
     `scratch.min_age_minutes` or `background.max_age_hours` (new, for example 24 h).
     Unreadable `/proc` still fails towards LIVE, as now.
  3. The container hold (`scratch_sweep.py:646-650`) fires only when a live command names the
     session directory **itself**: a path-component match where the next character is end,
     space, quote or `;`, not a `/child`. The child-level rule then decides the named child alone.
     Use the same path-component match at `scratch_liveness.py:256` and
     `scratch_archive_facts.py:56`.
  4. `harvest-background` (or the tracker on its next write) drops records whose process is gone.
  - Tests: an exited-pid record holds nothing; a live pid holds; a legacy record older than the
    limit holds nothing; a command naming `s-X/child.txt` holds only `child.txt`; `rv-p625` is
    not held by `rv-p625b`.

### 2. Cap and inventory count the session directory twice (DAEMON BUG): inflates by 3.72 GB and 27,408 dirs

- `core/scratch_inventory.py:116-120` (`inventory_from_report`) adds `report.rows`, which
  includes the session directory as one whole row (27,408 dirs), and then also every child row
  from `report.sessions`. Totals: 31,302 + 27,408 = 58,710 dirs, and 3.969 + 3.715 = 7.684 GB.
  These match the reported 58,708 dirs and 7,683,903,105 bytes exactly.
- Consequence: the bytes cap (4 GiB) reads as breached when real usage is 3.97 GB, under the cap.
  Directories (31.3k) are genuinely over the 25k cap. `scratch_cap_guard.py:133-168` then lists
  the session directory itself as the top "LIVE" pinning entry, and tells the agent to "end a LIVE
  one", which it cannot act on.
- Fix (TDD): skip a row that is a split session container (`_splits`/`is_session_dir_name`)
  when its children are listed, or exclude it from `_counts`. Test: one session directory with N
  children counts N children's totals once.

### 3. One session directory per coordinator session, and sessions are very long (DESIGN GAP): the container only ages with the session

- Sub-agents inherit the parent session id, so `scratch new` puts every agent's work in
  the coordinator's session directory. The container's own row is never packed
  (`scratch_sweep.py:686-717`, `_held_if_session`), which is correct. However, any container hold
  (cause 1) blankets everything inside, so the blast radius of one stale record is the whole
  8-day working set. Fixing cause 1 removes most of the harm. Also consider per-agent
  sub-containers (`s-.../a-<agent_id>/`) so a hold scopes to one agent.

### 4. Maximum-lifetime backstop is wired off (DAEMON GAP)

- `core/scratch_sweep.py:810` passes `birth=None` always, and `scratch_clock.py:10,54-55` says
  Phase 1 records no birth. The report notes "no birth time recorded: the maximum-lifetime
  backstop was not evaluated". The session directory has no `.scratch-session.json` manifest.
  A backstop would not override LIVE anyway, but it is the intended "nothing lives forever"
  guarantee. Fix: stamp birth in `scratch new` and read it here.

### 5. Data that is legitimately held (NOT bugs)

- Within TTL: 117 session children (about 140 MB, 2,013 dirs), 23 root files, and 44 worktree
  scratch entries. They are simply young and will become due.
- PROTECTED: 6 `tmp*/` fixtures with related repositories holding unpushed tips (correct).
- STUCK: `review-pr293` (250 MB, 3,888 dirs) holds test repositories with in-progress
  operations or unsafe git config, so git is not run in them. This is correct fail-closed
  behaviour. A human or agent must decide on it: archive with an explicit
  `scratch-sweep --apply` override for test fixtures, or delete by hand after review.
- `dr314/` (789 MB) contains 4 **registered** git worktrees (`git worktree list` shows
  `.../dr314/{base,head,prefix,prefix3a}`), and `measure-wt/` (105 MB) is another. Once cause 1
  is fixed these come out PROTECTED. Run `git worktree remove` (non-force) on them after checking
  they are clean. That is the agent's job and is not a sweep matter.
- Worktree scratch (`untracked/worktrees/*/untracked/scratch`, `.claude/worktrees/*/...`) is
  small (about 49 MB total) and is judged separately. It is not a material contributor.

## Where the bytes are

The bytes sit in a few large trees of copied source. No venvs or node_modules were found:
`find` saw no `.venv` or `node_modules` dirs, but 2,300+ `__pycache__` dirs.

| Entry (in session dir) | MB   | Dirs  | Content                                     | Held by         |
| ---------------------- | ---- | ----- | ------------------------------------------- | --------------- |
| rv-n758/mut2           | 1617 | ~6.4k | 58 mutation-test copies of `src/` (M1..M58) | stale bg record |
| dr314                  | 862  | 8,681 | 4 registered worktrees + copies             | stale bg record |
| rv-n767                | 350  | 5,817 | 3 source-tree copies (branch/red/main)      | stale bg record |
| rv-p625b               | 246  | 2,116 | mutant tree + src.tar, 5 `.git` markers     | stale bg record |
| review-pr293 (root)    | 239  | 3,888 | git test fixtures                           | STUCK (correct) |
| rv-n772                | 152  | 430   | mutant copies                               | stale bg record |
| measure-wt             | 121  | 1,959 | registered worktree                         | within TTL      |

The top 5 session children together are about 3.2 GB and 23.8k dirs. Each is held by a
background command that names the entry directly and has long since exited.

## Bug or data

- TDD fixes: cause 1 (tracker plus 3 readers), cause 2 (inventory double count), cause 4
  (birth stamp).
- Design follow-up: cause 3 (per-agent containers).
- Simply in TTL or correctly held: cause 5.

Once causes 1 and 2 are fixed, the next `housekeeping --run scratch-sweep-apply` would
archive about 813 entries (3.5 GB) to `untracked/scratch-archive/`, each restorable with
`scratch-sweep restore`. That brings scratch to about 0.5 GB and about 6k dirs, under both caps.

## Interim, without code changes (agent-doable)

Old lines in `untracked/background-processes.jsonl` hold nothing real (no live process names
scratch). Rotating that file (move it aside, do not delete it) would release the holds
immediately, and the sweep's own archive-then-remove keeps the no-loss guarantee. This is an
owner or coordinator call. It was not done here.
