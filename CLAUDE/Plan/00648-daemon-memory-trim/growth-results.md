# Plan 00648 Task 1.2: memory growth over a replayed session

Measured on main `41aeb90db` plus this task's script, Python 3.13, aarch64 Linux, in-process (one controller, no socket), by `scripts/measure_daemon_memory.py replay`. Each run is 50 warm-up events, a tracemalloc snapshot, N events, a second snapshot. The synthetic session cycles ten hook calls: PreToolUse/PostToolUse for Bash, Read and Edit, a status-line request, a sub-agent PreToolUse, a SubagentStop and a Stop. Each event appends two new request ids to a growing main transcript; each cycle has a new agent, a new agent transcript, and Edit paths and Bash commands that are new every time. Everything lives in a throwaway root; no real transcript is read.

## Reproduce

```
export PYTHONPATH=$PWD/src:$PWD
for n in 500 1500; do
  python scripts/measure_daemon_memory.py replay --root /path/new/run$n --events $n --snapshot-dir /path/snap$n > out$n.json
  python scripts/measure_daemon_memory.py diff --before /path/snap$n/before.snap --after /path/snap$n/after.snap --top 25 > diff$n.json
done
```

The daemon itself profiles with `HOOKS_DAEMON_TRACEMALLOC=1` (and `HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS=<n>`): snapshots land in `untracked/tracemalloc/`, and `diff` reads them. See [Performance/README.md](../../Performance/README.md).

A 5000-event run was started first and stopped at about 5,200 s of wall clock with no output (see the timing section), so the two scales are 500 and 1500.

Figures the script does not reproduce are marked "one-off manual observation" below.

## Candidate containers (entry counts at the start and end of the measured window)

| Candidate                                                     | 500 events | 1500 events | Grows with N? | Verdict                                                                                                             |
| ------------------------------------------------------------- | ---------- | ----------- | ------------- | ------------------------------------------------------------------------------------------------------------------- |
| `transcript_spend` per-transcript entries and request-id sets | 0 -> 0     | 0 -> 0      | no            | Bounded while agents stop: `record` evicts at SubagentStop. An agent that never stops keeps its set (not exercised) |
| `spend_ledger._caches`                                        | 1 -> 1     | 1 -> 1      | no            | Bounded (one per store dir)                                                                                         |
| `validation._REPO_DETECTION_CACHE`                            | 0 -> 0     | 0 -> 0      | no            | Not reached by these events; keyed by path with no cap                                                              |
| `config_cache._CACHE`                                         | 1 -> 1     | 1 -> 1      | no            | Bounded (one per project)                                                                                           |
| `shell_snapshot._cache`                                       | 0 -> 0     | 0 -> 0      | no            | Not reached; keyed by directory with no cap                                                                         |
| `path_exclusion._TOKEN_CACHE`                                 | 38 -> 38   | 38 -> 38    | no            | Bounded by the distinct glob patterns configured; no cap                                                            |
| `registry._DISCOVERY_CACHE`, `ConfigValidator._handler_cache` | 1, 14      | 1, 14       | no            | Bounded (event types and the handler set)                                                                           |
| `core/handler_history` record deque                           | fills      | fills       | up to 1,000   | Bounded: `deque(maxlen=1000)`; the 790 records in the diff are the fill-up, not a leak                              |
| `write_clobber_guard` per-session path set                    | 50 sites   | 150 sites   | up to 2,000   | Bounded by `_MAX_PATHS_PER_SESSION`; it fills with each new Edit path until the cap                                 |

The `handler_history` and `write_clobber_guard` rows are not among the script's entry counts: they come from the object counts in the tracemalloc `diff` output (the `handler_history.py` and `write_clobber_guard.py` sites), so "50 sites" and "150 sites" are allocation-site counts and "fills" is read from the diff, not from a size.

No candidate container grew without a bound. The Python-traced total was 2.77 MB at the end of the 500 run and 6.63 MB at the end of the 1500 run, and the diff of the 500 run is dominated by the two capped structures above (69,520 B and 18,936 B at `handler_history.py:96/102`).

## Top allocation-site growth (tracemalloc, by size growth)

| Rank | 500 events (bytes / objects)               | 1500 events (bytes / objects)              |
| ---- | ------------------------------------------ | ------------------------------------------ |
| 1    | `core/handler_history.py:96` 69,520 / 790  | `pathlib/_local.py:274` 3,844,856 / 2      |
| 2    | `core/handler_history.py:102` 18,936 / 789 | `core/handler_history.py:96` 69,520 / 790  |
| 3    | `core/router.py:75` 13,924 / 19            | `core/handler_history.py:102` 18,936 / 789 |
| 4    | `core/handler_history.py:105` 6,864 / 13   | `write_clobber_guard.py:130` 18,350 / 150  |
| 5    | `write_clobber_guard.py:130` 6,045 / 50    | `core/router.py:75` 13,924 / 19            |
| 6    | `jsonschema/_types.py:116` 5,358 / 114     | `write_clobber_guard.py:136` 7,680 / 0     |

Rank 1 at 1500 is one large allocation (2 objects, 3.8 MB) attributed to the `sys.intern` call in `pathlib`'s path parser. It is absent at 500. Frame depth is 1, so the diff cannot say which caller; it needs a deeper-frame run (`TRACE_FRAMES` in `tracemalloc_profile.py`). It is the largest unexplained item and the first to run down in Task 2.2. `router.py:75` appends the config footer to a reason string; its size does not move with N between the two runs.

## RSS (tracemalloc inflates it, so the shape matters, not the level)

| Events (1500 run) | 0       | 300     | 600     | 900     | 1200    | 1500    |
| ----------------- | ------- | ------- | ------- | ------- | ------- | ------- |
| VmRSS kB          | 114,448 | 116,248 | 122,280 | 129,300 | 140,204 | 145,204 |

RSS climbed 30.8 MB over 1,500 events (Pss 101,236 to 133,108 kB); the 500 run climbed 6.5 MB. The Python-traced total grew 3.9 MB over the same window, so most of the RSS climb is memory tracemalloc does not see (allocator arenas freed but retained, C-level buffers, subprocess output), or a transient. The curve steepens rather than flattens inside 1,500 events, and the abandoned 5000-event process held 147-162 MB when it was stopped (a one-off manual observation of that process's RSS; the script did not record it). This is the finding to chase in Task 2.2: no container above explains it.

## Time: a long session is superlinear

| Events | Total seconds | `Stop` calls (seconds) | The other nine kinds (seconds) |
| ------ | ------------- | ---------------------- | ------------------------------ |
| 500    | 307           | 249                    | 58                             |
| 1500   | 1,245         | 1,050                  | 195                            |

Three times the events took four times as long, and the time per 50 events rose from 24 s to 45 s across the 1500 run. The 5000-event run had produced nothing after about 5,200 s. 80-85% of all time is the `Stop` event: 5.0 s per Stop at 500 events, 7.0 s at 1500. A separate profile of one Stop on a 10-request and on a 2,000-request transcript took 3.11 s and 4.64 s (a one-off manual observation, not reproduced by the script; the 0.76 ms per request is derived from those two figures only), which suggests a Stop costs about 3 s fixed (its chain runs handlers on a worker thread, and the profile shows only the wait) plus about 0.76 ms per request in the transcript. One Stop exceeded the chain's 20 s dispatch budget and finished 402 s after it (also a one-off manual observation). The transcript-linear part would be a read of the growing transcript per Stop. `get_transcript_reader` is a bounded tail read, so the inference is that another Stop handler is the cause; this is an inference, not a measurement, as the thread-level profile that would name it was not run.

## Task 2.2 unit (b): the untraced RSS climb and the Stop cost, explained

Measured on current main plus the script's new `--no-trace` and `--complete-turns` options, same host. In-process replay, one thread.

### The untraced RSS climb is tracemalloc's own bookkeeping, plus the capped structures filling

| Run (1,500 events, flushed turns)                    | RSS at 0 events | RSS at 1,500 | Climb   |
| ---------------------------------------------------- | --------------- | ------------ | ------- |
| tracemalloc on (as Task 1.2 measured)                | 114.3 MB        | 137.0 MB     | 22.7 MB |
| tracemalloc off                                      | 107.1 MB        | 115.3 MB     | 8.3 MB  |
| tracemalloc off, `MALLOC_ARENA_MAX=1`                | 105.8 MB        | 112.1 MB     | 6.3 MB  |
| tracemalloc off, `malloc_trim(0)` at each checkpoint | 105.6 MB        | 111.9 MB     | 6.3 MB  |

- Allocator arenas are not the cause: one arena changes the climb by about 2 MB (run-to-run noise on this host), and `malloc_trim(0)` returns only 0.4 MB at any checkpoint. Threads are not the cause either: the process held one thread throughout.
- About 14 MB of the traced run's climb is tracemalloc's own per-allocation trace table, which the traced total does not include. That is why 30.8 MB of RSS sat beside 3.9 MB of traced growth.
- The remaining 6-8 MB is the two capped structures filling (1,000 decision records, 2,000 remembered paths) and lazy one-off state. It stops: untraced, 5,000 events, RSS is 107.0 / 113.2 / 115.3 / 116.3 MB at 0 / 1,000 / 1,500 / 2,000 events and then 116.3 MB (+-0.05 MB) at every checkpoint to 5,000. Growth is bounded; no allocator change is warranted, so none was made. `tests/unit/handlers/pre_tool_use/test_write_clobber_guard_caps.py` and `tests/unit/core/test_history_default_cap.py` (Task 2.2 unit a) hold both caps.

### A Stop: 3 s is the unflushed-turn poll; the transcript-linear part was its per-poll re-parse

Profiled per handler on a Stop with a text-less transcript tail (what the replay produced): all of it is `auto-continue-stop.handle`, in `_await_fresh_assistant_message`, which sleeps 0.1 s up to 30 times (a deliberate 3 s budget, pinned by `test_stop_poll_budget.py`) and re-parsed the 1 MiB tail on every attempt. The 3 s is therefore paid only when the turn's text has not flushed; the replay's synthetic requests carried no text, so every replayed Stop paid it. A flushed turn returns before the poll (`--complete-turns`): 1,500 events, 150 Stops, 25.5 s total, 0.17 s per Stop, against 5.26 s per Stop (263 s / 50) in the 500-event traced run on main.

| Stop on an unflushed tail, one process   | 10 requests | 2,000 requests | per request |
| ---------------------------------------- | ----------- | -------------- | ----------- |
| Before (re-parse every attempt)          | 3.08 s      | 3.8-4.2 s      | 0.4 ms      |
| After (parse only when the file changed) | 3.07 s      | 3.18 s         | 0.05 ms     |

After the fix an unchanged file costs one `stat` per attempt, so the cost no longer scales with the transcript until the 1 MiB tail cap (about 4,500 of these requests), where it flattens either way. At 8,000 requests a Stop took 3.3-3.5 s.

## What the run does not show

- A sub-agent that never reaches SubagentStop (its `transcript_spend` set is never evicted): the replay stops every agent.
- Growth that needs a real project's size: the root is a nearly empty repository, so the whole-repository git scan of Task 1.1 is flat here.
- The daemon's socket path: the replay calls the controller directly.
