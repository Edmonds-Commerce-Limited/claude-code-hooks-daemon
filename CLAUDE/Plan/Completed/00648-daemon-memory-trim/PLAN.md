# Plan 00648: daemon memory trim

**Status**: Complete (2026-12-05)
**Created**: 2026-12-04
**Owner**: dev
**Priority**: High
**GitHub Issue**: #401
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Every Claude Code session runs one hooks daemon, and each one holds hundreds of MiB. An estate memory audit counted 38 daemons using 4,256 MiB PSS: 30-387 MiB per session, median 120 MiB. This repository's own daemon sat at 324-355 MiB RSS, with a 455 MiB high-water mark, after 2.5 hours; another session's sat at 324 MiB after 7 hours. The owner's standing ask, relayed verbatim: "hundreds of MB per hooks daemon adds up. I suggest that hooks daemon starts to look at memory usage and we try to find ways to trim the fat".

There is no memory ceiling, watchdog or recycle today. The only automatic exit is the idle timeout, and every hook call resets it (GitHub #401). Nothing has been profiled, so this plan measures first and cuts what the measurement names.

## Goals

- A repeatable measurement of the daemon's memory: the baseline after start (imports and handler load), and growth over a long session, attributed by module and allocation site.
- Cut the baseline and the growth where the measurement points, each cut verified by the same measurement.
- A safety net for whatever growth remains: a configurable RSS ceiling that recycles the daemon cleanly between requests.

## Non-Goals

- Rewriting handlers for speed. This plan is about memory only.
- Changing what any handler decides.

## Tasks

### Phase 1: Measure

- [x] ✅ **Task 1.1**: Baseline. Measure RSS, PSS and USS of a freshly started daemon, and `python -X importtime` for its imports. List the heaviest modules and handlers loaded at start that most sessions never use. Done: see [BASELINE.md](BASELINE.md) (script `scripts/measure_daemon_memory.py`).
- [x] ✅ **Task 1.2**: Growth. Run a daemon under `tracemalloc` (opt-in, behind an environment variable) through a replayed long session: tool calls, sub-agent stops, status-line ticks. Diff snapshots by allocation site. The candidates the source read named (#401) are `transcript_spend` per-transcript request-id sets and whole-tail reads, plus module-level dicts in `validation`, `config_cache`, `spend_ledger`, `shell_snapshot`, `path_exclusion` and `registry`. Done: see [growth-results.md](growth-results.md) (`HOOKS_DAEMON_TRACEMALLOC`, `scripts/measure_daemon_memory.py replay` and `diff`).
- [x] ✅ **Task 1.3**: A `hooks-daemon` verb or status field that reports the daemon's own RSS and peak, so seats can see it without `ps`.

### Phase 2: Trim

- [x] ✅ **Task 2.1**: Lazy-load handlers and heavy modules that are disabled or rarely fire, guided by Task 1.1. Done for BASELINE row 3 (command-only imports off the daemon start path, PR #434, about 0.9 MB in a running daemon; [lazy-load-results.md](lazy-load-results.md)). Row 2 (load only enabled handlers) is deferred as a feature-sized change of its own: [lazy-load-analysis.md](lazy-load-analysis.md).
- [x] ✅ **Task 2.2**: Bound or evict every cache and per-session structure that Task 1.2 shows growing, with tests that hold the bound. Targets from [growth-results.md](growth-results.md):
  - RSS grows with the event count while the Python-traced total stays flat. Find the untraced growth first (allocator fragmentation, a C extension or per-event subprocess output); that is where the RSS climb is.
  - `core/handler_history.py` record deque and `write_clobber_guard` per-session path set: bounded by their caps (1,000 records, 2,000 paths), so they only need the cap kept under test.
  - `utils/path_exclusion._TOKEN_CACHE`, `shell_snapshot._cache`, `validation._REPO_DETECTION_CACHE`, `config_cache._CACHE`, `registry._DISCOVERY_CACHE`: no growth with N here; give the ones keyed by an open-ended value (`_TOKEN_CACHE` by pattern, `shell_snapshot._cache` by directory, `_REPO_DETECTION_CACHE` by path) a size cap anyway, since a real session has more distinct keys than this replay.
  - `transcript_spend` entries: evicted at SubagentStop, so bounded while agents stop; an agent that never stops keeps its request-id set. Add an idle eviction.
  - Stop events cost seconds each and grow with the transcript (see the timing table); that makes a long session's total time quadratic. Re-measure now that Task 2.3 streams the reads, then find the remaining transcript-linear part.
  - Done (unit a): `_TOKEN_CACHE` (512), `shell_snapshot._cache` (64) and `_REPO_DETECTION_CACHE` (256) are `BoundedFifoMap`s with named caps (the map moved to `utils/bounded_fifo_map.py`, the old path re-exports it); `transcript_spend` drops entries idle past `IDLE_EVICTION_SECONDS` (3,600, injected clock); the `handler_history` (1,000) and `write_clobber_guard` (2,000 paths, 32 sessions) caps are now under test.
  - Done (unit b): the untraced RSS climb is tracemalloc's own trace table plus the two capped structures filling, not arenas or threads (replay of 1,500 events: +22.7 MB traced, +8.3 MB untraced; `MALLOC_ARENA_MAX=1` +6.3 MB; `malloc_trim` frees 0.4 MB; untraced RSS plateaus at 116.3 MB from 2,000 to 5,000 events), so no allocator change. A Stop's fixed 3 s is the deliberate unflushed-turn poll (the replay's text-less records triggered it every time), and its transcript-linear part was the poll re-parsing the 1 MiB tail each attempt: it now re-parses only when the file changed (2,000-request Stop: 0.8 s of growth to 0.1 s). `scripts/measure_daemon_memory.py replay` gained `--no-trace` and `--complete-turns`. Figures in [growth-results.md](growth-results.md).
- [x] ✅ **Task 2.3**: Stream transcript reads instead of reading a whole tail into memory. Done: `utils/transcript_stream.py` (forward and reverse bounded-chunk line streamers) now serves `transcript_spend`, `TranscriptReader.load_tail`, `human_presence`, `model_fallback_records`, `stop_hook_helpers`, `goal_loop.read_new_lines` and `transcript_tail.read_tail`. On a 105 MB synthetic transcript the first spend read peaks at 10.4 MB (was 322.7 MB); the tail readers fell from 3-6 MB to 0.15-2.8 MB.
- [x] ✅ **Task 2.4**: Trim the whole-repository git scan. The event scan shared by the two SessionStart sweeps is narrowed with the protected-glob pathspecs (as the index build already was), the stored `all_paths` union is deleted, and `protected_relpaths` sorts a chain of the state sets. Review fix: a narrowed scan also streams the full ignored listing (`run_git_records`, in a thread beside the other listings) and keeps only symlinks, so an ignored untracked link whose target is protected is no longer lost, for the sweeps and the index build alike (the stream runs git in its own process group, killed whole on timeout or early exit). The listings now use `-z`, so non-ASCII protected names are no longer C-quoted and missed. Measured with tracemalloc on a working copy of 228k ignored files (event scan): retained 53.3 MB to 1.6 MB, peak 84.4 MB to 2.5 MB, wall 2.28 s (main) / 1.81 s (before the symlink fix) / 2.2 s (after); protected verdicts identical (23 files, same list).
- [x] ✅ **Task 2.5**: Attribute the live climb the replay does not reproduce. The `/workspace` daemon, restarted on main at 114 MiB with every Phase 2 change and the ceiling in, read 225 MiB RSS with a 391 MiB peak 11 minutes later. In those minutes a `git merge` ran (its PostToolUse chain, which includes the merge QA plan and docs sweeps, overran its 20 s budget) and a `branch-sweep` ran. Which of these, if either, holds the memory is not yet measured. Profile the daemon across each with `HOOKS_DAEMON_TRACEMALLOC`, then cap or move out of process whatever holds it.
  - Attributed (tracemalloc, one daemon per probe): the `branch-sweep` CLI never calls the daemon. Three whole-tree jobs in daemon threads hold the memory. The scratch-inventory classification (SessionStart `scratch_sweep` and the `scratch_inventory_refresher` trigger) runs 73-85 s, peaks +131 MB and leaves +26-30 MB of allocator high-water. The link index holds 24 MB for 44k directories and held a stale copy beside its rebuild (peak about 48 MB). The protected-file index holds about 5 MB. On a `git merge`, `merge_qa_report` retains about 15 MB the first time (12.6 MB plan-QA sweep, 2.3 MB docs QA) and about 2.5 MB after. Together these account for about 160-180 MB of the 225/391 MiB reading; the rest is not attributed.
  - Done: the scratch-inventory refresh runs in a short-lived child process (`scratch-inventory-refresh`, PR #441). After that merge the restarted daemon reads 113 MiB RSS (peak 113 MiB).
  - Done: a stale or corrupt link index drops its listings while its rebuild runs (PR #442).
  - Attributed after both fixes: a daemon restarted at a compact still read 371 MiB (peak 389) 14 minutes later. The nitpick pseudo-event held it: with its per-session offset only in memory, its first fire after a restart json-parsed the whole transcript from byte 0 (228 MB here; 199 MB at `json.loads`, traced peak 233 MB, +77 MB allocator high-water kept) and then dropped every record older than the daemon. SessionStart(compact) itself costs about 36 MB (the link and protected-file indexes).
  - Done: the nitpick first read scans backwards to the first record at or after the daemon start and parses only from there, under a per-session lock (PR #445).
  - Re-measured live with all three in: 117 MiB after the restart, 139 MiB (peak 139) at 14 minutes, against 371 MiB (peak 389) at the same age before #445.
  - Decided: the first-use `merge_qa_report` cost (about 15 MB, then about 2.5 MB per merge) stays in process. It is bounded, paid once per daemon, and well under the ceiling; a child per merge would cost more than it saves.

### Phase 3: Ceiling

- [x] ✅ **Task 3.1**: A configurable RSS ceiling (PR #435; default 768 MiB, shown in `status`; `tests/integration/test_rss_recycle_keeps_hook_calls_flowing.py` recycles a daemon without dropping a hook call). The daemon checks its RSS between requests and, past the ceiling, recycles itself cleanly: it removes its socket and PID file, finishes its in-flight requests and exits, and the next hook call (or the client's one resend, for a call that had already found the old daemon) lazy-starts a successor, so no hook call is denied for it. It is on by default with a generous value, floored at 256 MiB (or 0 for off), logged, and shown in status whether or not a daemon runs. A daemon over the ceiling at its first check logs an ERROR and keeps serving.

## Success Criteria

- [x] The measured baseline and the measured growth over a replayed long session, before and after, are both recorded in this plan ([BASELINE.md](BASELINE.md), [growth-results.md](growth-results.md), Task 2.5).
- [x] The fresh-start RSS is measurably lower, and growth over the replayed session is bounded. Met for the running daemon, not for the instant of start: the fresh-start RSS itself is essentially unchanged (111-114 MiB in BASELINE.md before, 111-123 MiB at restart after; Task 2.1 saved about 0.9 MB). What fell is the RSS a daemon reaches once it runs: before, 324-355 MiB in a long session with a 455 MiB high-water, and 371-389 MiB within 14 minutes of a restart; after, 139 MiB at 14 minutes. Replay growth plateaus (Task 2.2 unit b).
- [x] The RSS ceiling recycles a daemon in a test without dropping a hook call.
- [x] Shipped changes sit in the pending-release holding area (CLAUDE/UPGRADES/UNRELEASED/) until a release: release notes 184-185, 187-188, 190-191, 193-196 and 198 (197 is Plan 00474's).

## Delivery & Milestones

- GitHub #401 filed.
