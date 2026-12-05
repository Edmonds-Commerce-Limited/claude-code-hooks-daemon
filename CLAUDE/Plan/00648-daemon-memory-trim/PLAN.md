# Plan 00648: daemon memory trim

**Status**: In Progress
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

- [ ] ⬜ **Task 2.1**: Lazy-load handlers and heavy modules that are disabled or rarely fire, guided by Task 1.1.
- [ ] ⬜ **Task 2.2**: Bound or evict every cache and per-session structure that Task 1.2 shows growing, with tests that hold the bound. Targets from [growth-results.md](growth-results.md):
  - RSS grows with the event count while the Python-traced total stays flat. Find the untraced growth first (allocator fragmentation, a C extension or per-event subprocess output); that is where the RSS climb is.
  - `core/handler_history.py` record deque and `write_clobber_guard` per-session path set: bounded by their caps (1,000 records, 2,000 paths), so they only need the cap kept under test.
  - `utils/path_exclusion._TOKEN_CACHE`, `shell_snapshot._cache`, `validation._REPO_DETECTION_CACHE`, `config_cache._CACHE`, `registry._DISCOVERY_CACHE`: no growth with N here; give the ones keyed by an open-ended value (`_TOKEN_CACHE` by pattern, `shell_snapshot._cache` by directory, `_REPO_DETECTION_CACHE` by path) a size cap anyway, since a real session has more distinct keys than this replay.
  - `transcript_spend` entries: evicted at SubagentStop, so bounded while agents stop; an agent that never stops keeps its request-id set. Add an idle eviction.
  - Stop events cost seconds each and grow with the transcript (see the timing table); that makes a long session's total time quadratic. Re-measure now that Task 2.3 streams the reads, then find the remaining transcript-linear part.
  - Done (unit a): `_TOKEN_CACHE` (512), `shell_snapshot._cache` (64) and `_REPO_DETECTION_CACHE` (256) are `BoundedFifoMap`s with named caps (the map moved to `utils/bounded_fifo_map.py`, the old path re-exports it); `transcript_spend` drops entries idle past `IDLE_EVICTION_SECONDS` (3,600, injected clock); the `handler_history` (1,000) and `write_clobber_guard` (2,000 paths, 32 sessions) caps are now under test. Still open: unit (b), the untraced RSS climb and the Stop cost.
- [x] ✅ **Task 2.3**: Stream transcript reads instead of reading a whole tail into memory. Done: `utils/transcript_stream.py` (forward and reverse bounded-chunk line streamers) now serves `transcript_spend`, `TranscriptReader.load_tail`, `human_presence`, `model_fallback_records`, `stop_hook_helpers`, `goal_loop.read_new_lines` and `transcript_tail.read_tail`. On a 105 MB synthetic transcript the first spend read peaks at 10.4 MB (was 322.7 MB); the tail readers fell from 3-6 MB to 0.15-2.8 MB.
- [x] ✅ **Task 2.4**: Trim the whole-repository git scan. The event scan shared by the two SessionStart sweeps is narrowed with the protected-glob pathspecs (as the index build already was), the stored `all_paths` union is deleted, and `protected_relpaths` sorts a chain of the state sets. Review fix: a narrowed scan also streams the full ignored listing (`run_git_records`, in a thread beside the other listings) and keeps only symlinks, so an ignored untracked link whose target is protected is no longer lost, for the sweeps and the index build alike (the stream runs git in its own process group, killed whole on timeout or early exit). The listings now use `-z`, so non-ASCII protected names are no longer C-quoted and missed. Measured with tracemalloc on a working copy of 228k ignored files (event scan): retained 53.3 MB to 1.6 MB, peak 84.4 MB to 2.5 MB, wall 2.28 s (main) / 1.81 s (before the symlink fix) / 2.2 s (after); protected verdicts identical (23 files, same list).

### Phase 3: Ceiling

- [ ] ⬜ **Task 3.1**: A configurable RSS ceiling. The daemon checks its RSS between requests and, past the ceiling, restarts itself cleanly (the socket stays answerable; no hook call is lost). It is on by default with a generous value, logged, and shown in status.

## Success Criteria

- [ ] The measured baseline and the measured growth over a replayed long session, before and after, are both recorded in this plan.
- [ ] The fresh-start RSS is measurably lower, and growth over the replayed session is bounded.
- [ ] The RSS ceiling recycles a daemon in a test without dropping a hook call.
- [ ] Shipped changes sit in the pending-release holding area (CLAUDE/UPGRADES/UNRELEASED/) until a release.

## Delivery & Milestones

- GitHub #401 filed.
