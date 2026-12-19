# Plan 00658 Phase 1, round 2: start-up, a checked per-call run, the relay, and a live sampler

Roadmap Phase 1 ("Measure first"), Tasks 1.5, 1.2, 1.6 and the groundwork for 1.3. The numbers are also in
[261213-phase1-measurements-r2.json](261213-phase1-measurements-r2.json). Measurement only: nothing in `src/`,
`tests/`, `scripts/` or any `.claude/` config changed, and the live daemon was only read through `/proc`.

## Machine, trees and host load

| Fact              | Value                                                                                         |
| ----------------- | --------------------------------------------------------------------------------------------- |
| CPU               | ARM Neoverse-N1, 16 cores (aarch64, Linux 7.3.8-200.fc44, container)                          |
| Python            | 3.13.5 (`/workspace/untracked/venv-workspace-py313-ee75a947`)                                 |
| main              | `0cae2db25`, extracted with `git archive` into session scratch, imported via `PYTHONPATH`     |
| Installed daemon  | PID 3037166, started 2026-12-12 18:48:08 UTC from `/workspace` (HEAD `0cae2db25` since 10:03) |
| Relay             | `/workspace/untracked/bin/hooks-relay`, 659,808 bytes                                         |
| Host load (1 min) | **0.5 to 1.6 for every number below** (each table gives its own range)                        |

**The installed daemon runs the same code as main.** `/workspace` has been at `0cae2db25` since 10:03 UTC on 12-12,
its `src/` is clean, and the daemon started at 18:48 that day from the editable install, which points at
`/workspace/src`. So "installed vs main" is one code base observed two ways: a fresh isolated instance (main) and
the long-running live process (installed). Where a number can only come from a fresh process, the installed column
says so.

**The host was quiet this time** (load about 1 on 16 cores, against 18 to 38 for round 1 and 6 to 9 for Plan 00659).
Absolute values here are therefore usable, and lower than both earlier rounds.

## Method

- **Isolation.** Every daemon this round started was a separate instance: project root = the main snapshot in
  session scratch (made a throwaway git repo so the daemon's git calls work), `PYTHONPATH` = its `src/`, socket and
  per-event sockets pinned to a private `/tmp/hooks-daemon-0/p658/` through `CLAUDE_HOOKS_SOCKET_PATH` and
  `HOOKS_DAEMON_EVENTS_DIR`. The bench checks `/proc/<pid>/environ` to prove the daemon imported main's tree, and
  stops it at the end (`cli stop`, no kill needed in any run). The live daemon's socket was never written to.
- **Responses are checked.** Every response is parsed; its decision must match the expected one (allow for Read,
  Edit, Bash, Write; `deny` carrying `R-GIT-RESET-HARD` for the control), and any `hookSpecificOutput` must name
  `PreToolUse`. The run counts only if all pass. **900 of 900 passed.** Read answered `{}`; Edit, Bash and Write
  answered allow with `additionalContext`; the control answered deny with the rule ID. So the chain really ran.
- **Payloads** carry every field Claude Code sends: a UUID `session_id`, a `transcript_path` to a 300-entry JSONL
  transcript, `cwd`, `permission_mode`, `hook_event_name`, `tool_name`, `tool_input`, `tool_use_id`. Write16k uses
  the content of `scripts/perf/payloads/write16k.json`.
- **Per call** the bench reads the daemon's `/proc` before and after: wall time at the client; process CPU from
  `/proc/<pid>/stat` (10 ms ticks, so only the mean over many calls is given); peak RSS as VmHWM after the call
  minus VmRSS before it, with VmHWM reset per call via `/proc/<pid>/clear_refs` (allowed on our own instance only);
  and `/proc/<pid>/io` deltas.

### Two things found while setting this up

1. **Per-thread CPU misses the handler work.** Each request runs in a worker thread that has exited by the time
   the response arrives, so summing `/proc/<pid>/task/*/schedstat` sees only the event-loop thread (2.3 to 3.3 ms
   per call, whatever the payload). Process-level `stat` ticks include exited threads and are what the tables use.
   The per-thread number is kept in the JSON as `surviving_threads_cpu_ms`.
2. **A daemon whose socket path falls back to `/tmp` binds its per-event sockets in a SHARED directory.** With the
   scratch project's long path, the legacy socket fell back to `/tmp/hooks-daemon-0/hooks-daemon-<hash>.sock`, and
   the server then derived its events dir from that socket's parent (`server.py:1989`, `:2475`, calling
   `get_event_socket_dir_from_untracked(socket_path.parent)`): `/tmp/hooks-daemon-0/events-<host>`, the same for
   every project that falls back. The forwarder looks in the per-project `hooks-daemon-<hash>-events` instead, so
   per-event delivery cannot work for such a project, and two such daemons rebind each other's sockets. My first two
   attempts did this before the fix (`--runtime-dir`); each instance was stopped, and `cli stop` removed the
   directory. No live traffic goes there: the installed daemon uses `/workspace/untracked/events-<host>`. This is
   main's behaviour and is worth its own issue.

## Task 1.5: start-up CPU and imports (main `0cae2db25`)

Script: `evidence/phase1/startup_probe.py`. Each sample is a fresh process doing what `cmd_start` does before it
binds (the probe of `scripts/release/check_startup_budget.py`): import the CLI, load the config, build the
controller with non-essential steps deferred. 7 samples per config after a warm-up run. Load 1.07 to 1.58.

| Config (PreToolUse handlers)           | CPU median | min to max   | import | config load | controller build | wall median | modules |
| -------------------------------------- | ---------- | ------------ | ------ | ----------- | ---------------- | ----------- | ------- |
| shipped `hooks-daemon.yaml.example`    | **1.72 s** | 1.69 to 1.93 | 0.68 s | 0.85 s      | 0.20 s           | 1.77 s      | 1,092   |
| main's own `.claude/hooks-daemon.yaml` | **1.76 s** | 1.75 to 2.46 | 0.67 s | 0.86 s      | 0.22 s           | 1.82 s      | 1,146   |

- **Against #457's 1.9 to 2.0 s:** 1.72 s, about 10% lower, and under the 2 s budget, on a quieter host. Since both
  are CPU seconds, load moves them less than wall time; the gap is within what one release's changes can make, so
  read it as "no regression since v3.77.0", not as a win.
- **The full daemon start** (separate instance, from `start` to settled, includes deferred steps and the relay
  self-repair): `start` returned after 2.8 s wall, the daemon settled 11 s later, having used **2.06 s** of CPU
  (load 0.7). Round 1 recorded 1.41 s at settle under load 33 on 3.79.0 (`086a7ad08`), with 5.4 s for `start`.
- **Installed daemon:** not measurable without restarting it (it started at 18:48 on 12-12). Same code as main.

**Import breakdown** (`-X importtime`, one extra run per config; importtime inflates what it times, so these sum to
more than the CPU above):

| Measure (example config)                   | Value                    |
| ------------------------------------------ | ------------------------ |
| Modules imported                           | 1,000, of which 690 ours |
| Total self time                            | 1,387 ms                 |
| `claude_code_hooks_daemon` self time       | **1,076 ms (78%)**       |
| pydantic + pydantic_core + annotated_types | 84 ms                    |
| asyncio / yaml / email / psutil            | 25 / 21 / 15 / 13 ms     |

Slowest single modules by self time: `config.models` 99 ms, `pydantic_core.core_schema` 22 ms,
`core.hook_result` 22 ms (165 ms cumulative), `utils.secret_file_matching` 19 ms, `utils.process_probe` 19 ms,
`core.result_types` 16 ms, `core.branch_inventory` 15 ms (52 ms cumulative), `utils.recursive_search` 12 ms. The
repo config pulls 46 more modules (1,046), nearly all handler modules. **Third-party imports are about a tenth of
the import time; the daemon's own 690 modules are the rest**, which matches #457's reading that loading less,
not a faster language, is what shrinks start-up.

## Task 1.2: a checked per-call run

Script: `evidence/phase1/percall_bench.py`. Isolated main daemon, 60 rounds of 5 payloads through 3 paths (900
calls, all checked and all passing), after 5 warm-up rounds. Load 0.92 to 1.45 during the run.

### main (isolated instance), socket path

| Payload      | Wall p50 | Wall p90 | Server CPU (mean) | Peak RSS over pre-call | read_bytes | write_bytes (mean) | rchar  |
| ------------ | -------- | -------- | ----------------- | ---------------------- | ---------- | ------------------ | ------ |
| Read         | 4.9 ms   | 5.3 ms   | 5.0 ms            | 0 KiB                  | 0          | 341 B              | 2.4 KB |
| Edit         | 9.3 ms   | 9.8 ms   | 9.2 ms            | 0 KiB                  | 0          | 614 B              | 2.4 KB |
| Bash         | 12.0 ms  | 13.0 ms  | 12.1 ms           | 0 KiB                  | 0          | 546 B              | 2.4 KB |
| Write, 16 KB | 119.0 ms | 121.2 ms | 118.9 ms          | 0 KiB                  | 0          | 478 B              | 2.5 KB |
| deny control | 4.8 ms   | 5.2 ms   | 4.5 ms            | 0 KiB                  | 0          | 205 B              | 2.4 KB |

Server CPU is the mean over all 180 calls of that payload (all paths; the daemon does the same work on each).

- **Memory per call:** after warm-up no call raised VmHWM above its pre-call RSS by even one page, max 0 KiB over
  900 calls. The warm-up's 75 calls raised RSS from 110,792 to 111,808 KiB (+1,016 KiB) and the measured 900 calls
  added nothing more. So per-call memory is first-touch growth, then nothing.
- **Disk:** zero `read_bytes` (everything from page cache). `write_bytes` averages 200 to 700 B per call, which is
  the verdict log append counted in 4 KiB pages. Over 900 calls: 446,464 bytes written, 4.3 MB `rchar` (mostly
  the payloads read off the socket and small files), no device reads.
- **Write16k is the one expensive call: 119 ms of CPU**, 10 times a Bash call. Plan 00659 §1 put 103 of its
  120 ms in `block-secret-file-read`. That is unchanged on main, and on a quiet host it is the whole wall time.
- **The `git reset --hard` deny path is fixed: 4.8 ms**, against 150 ms in round 1 (the uncached YAML re-parse in
  `load_meta_worktree_spec`). It is now the cheapest payload, because the chain stops at the deny.

### Installed daemon (live, read-only)

Per-call numbers need requests the bench controls, which means writing to the live socket; the brief allows only
ordinary hook traffic, so **no per-call run was made against it**. Its `/proc`, read only:

| Measure                          | Lifetime, 18:48:08 to 03:34:56 UTC (8 h 47 m) | 10-minute window, 03:25:05 to 03:34:56 |
| -------------------------------- | --------------------------------------------- | -------------------------------------- |
| VmRSS                            | 281,392 KiB at the end                        | 281,392 to 281,680 KiB (flat)          |
| VmHWM (lifetime peak)            | 319,680 KiB                                   | unchanged                              |
| PSS / anonymous / swap           | 272,734 / 268,892 / 3,552 KiB                 | unchanged                              |
| CPU                              | 684.0 s (2.2% of one core on average)         | 7.07 s (1.2%)                          |
| `rchar` (all reads, incl. cache) | 16.2 GB (513 KB/s)                            | 84.9 MB (144 KB/s)                     |
| `wchar`                          | 1.50 GB (47 KB/s)                             | 27.9 MB (47 KB/s)                      |
| `read_bytes` (from the device)   | 638 MB                                        | 106 KB                                 |
| `write_bytes` (to the device)    | 241 MB                                        | 2.05 MB (3.5 KB/s)                     |
| Threads / fds                    | 5 / 39                                        | 5 / 39                                 |

Load 0.54 to 1.53 in the window, which carried this session's own hook traffic and whatever other sessions sent;
the event count is not readable from outside, so per-call figures cannot be derived from these rates.

- **The live process is 2.5 times a fresh one:** 281,392 KiB against 110,792 KiB idle for the isolated main
  instance on the same code, and its peak was 319,680 KiB. Round 1 saw 179,224 KiB after 5 h 36 m on an older
  build. Task 1.3 has to say what holds the extra 170 MiB.
- **It reads a lot:** 16.2 GB of `rchar` in under 9 hours, about 200 times its `write_bytes`. Nearly all of it is
  served from the page cache (638 MB from the device), but at the isolated instance's 2.4 KB per call it would
  take some 6.7 million calls; per-call reads cannot explain it. Subprocess output read through pipes, transcript
  scans and periodic sweeps are candidates; Task 1.3 and 1.4 should attribute it.

### Comparison with earlier rounds

| Number                      | Plan 00659 §1 (load 6 to 9) | Round 1, 261211 (load 18 to 38) | This round, main (load about 1.3) |
| --------------------------- | --------------------------- | ------------------------------- | --------------------------------- |
| Read: CPU / socket wall p50 | 3.4 ms CPU                  | 6 ms wall                       | 5.0 ms CPU, 4.9 ms wall           |
| Edit                        | 7.2 ms CPU                  | 11 ms wall                      | 9.2 ms CPU, 9.3 ms wall           |
| Bash                        | 10.7 ms CPU                 | 14 to 15 ms wall                | 12.1 ms CPU, 12.0 ms wall         |
| Write 16 KB                 | 120.1 ms CPU                | not run                         | 118.9 ms CPU, 119.0 ms wall       |
| `git reset --hard` deny     | not run                     | 150 ms wall                     | 4.5 ms CPU, 4.8 ms wall           |
| Idle RSS, settled           | 101,176 KiB (in process)    | 95,980 KiB                      | 110,792 KiB (PSS 101,078)         |
| First calls' growth         | not run                     | +2.9 MiB per first 500          | +1,016 KiB over the first 75      |
| Disk written per call       | 860 B, one handler          | 385 B                           | 200 to 700 B                      |

Plan 00659's CPU was in-process handler CPU (`hot_path_bench`); this round's is the whole daemon process, which
also pays socket, JSON and thread start, so the 1 to 2 ms difference on small payloads is expected. **Idle RSS rose
by about 14.8 MiB since round 1** (3.79.0 at `086a7ad08` to main): more modules (1,146 now), not traffic.

## Task 1.6: the relay

Scripts: `evidence/phase1/percall_bench.py` (paths) and `evidence/phase1/relay_rss.py` (RSS with a stub socket).

| Path, per call (main daemon, interleaved, 60 rounds) | Read wall p50 | Bash wall p50 | Write16k wall p50 | Client CPU p50  |
| ---------------------------------------------------- | ------------- | ------------- | ----------------- | --------------- |
| socket, a Python client (no process)                 | 4.9 ms        | 12.0 ms       | 119.0 ms          | none            |
| relay, called directly                               | 5.9 ms        | 13.2 ms       | 120.7 ms          | 1.06 to 1.24 ms |
| forwarder (bash), then relay: today's hook command   | 11.8 ms       | 19.1 ms       | 126.7 ms          | 6.88 to 7.32 ms |

- **The forwarder hop costs 5.8 to 6.2 ms of wall time on every payload** (forwarder minus relay, p50), and
  **about 5.8 ms of client CPU** (6.9 to 7.3 against 1.1 to 1.2). Round 1 measured 7.4 ms wall and 7.3 ms CPU
  under load 18 to 38; Plan 00659 §4 measured 7.7 and 6.9. Same conclusion, smaller number on a quiet host.
- **The relay itself adds 1.0 to 1.7 ms** over a raw socket client (1.1 ms on Read). Round 1: 1.5 ms.
- **Relay memory:** 576 KiB RSS while it runs (48 KiB anonymous, 528 KiB file-backed), VmPeak 2,872 KiB, median of
  30 runs against a stub socket. **Idle: nothing resident**, since it is one process per hook event. Round 1: 580 KiB
  and 52 KiB. The bash that runs the forwarder is 2,876 KiB on its own.
- **Server side does not change with the path:** the daemon's CPU and I/O per payload are the same within the 10 ms
  tick resolution on all three paths.

## Task 1.3 groundwork: the sampler

Script: `evidence/phase1/rss_sampler.py`. One JSON line per interval: UTC time, load average, VmRSS, VmHWM,
RssAnon, RssFile, VmSwap, threads, `smaps_rollup` Rss / Pss / Pss_Anon / Anonymous / Private_Dirty, the `/proc` io
counters, CPU seconds and fd count. It only reads `/proc`, never touches `clear_refs`, and defaults to the installed
daemon's PID file.

```bash
PY=/workspace/untracked/venv-workspace-py313-ee75a947/bin/python
$PY CLAUDE/Plan/00658-plugin-system-design/evidence/phase1/rss_sampler.py <out.jsonl> --interval 3600 --duration 43200
```

**Proof:** 3 samples at a 10 s interval (`--interval 10 --duration 25`) on the live daemon at 03:23:38 to 03:23:58
UTC, each line well-formed with every field. RSS 281,416 KiB, PSS 271,378 KiB, VmHWM 319,680 KiB, 5 threads, 39 fds.

## What is still missing

- **Task 1.3:** the day-long growth curve (the sampler is ready) and the `tracemalloc` snapshots, which need code in
  the daemon or a separate instance driven for hours. The live process at 281 MiB after 8.5 h is 2.5 times a fresh
  instance's 108 MiB; what holds the difference is the open question.
- **Task 1.4:** the subprocess-spawning handlers (child CPU, how often they fire). Not attempted.
- **A per-call run on the installed daemon:** not possible read-only. A live-daemon figure needs an agreed window in
  which the bench may use its socket, or per-request timing exported by the daemon itself.
- **#457's lifecycle chains** (SessionStart after compaction, PostToolUse after a merge): not attempted.
- **Task 1.7** (scripts as `scripts/perf/` tools with tests, baselines and budgets): not attempted; the scripts
  here are evidence, not tools.

## Rerunning

From the worktree root, with `S=CLAUDE/Plan/00658-plugin-system-design/evidence/phase1`, `O` a scratch dir and
`M` a main snapshot (`git -C /workspace archive <sha> | tar -x -C $M`, then `git init`, add and commit in `$M` so
the daemon has a repository):

```bash
$PY $S/startup_probe.py $M/src $O/startup.json --samples 7
$PY $S/percall_bench.py $M $O/percall --src $M/src --rounds 60 --warmup 5 --paths socket,relay,forwarder \
    --runtime-dir /tmp/hooks-daemon-0/p658
$PY $S/relay_rss.py $O/relay_rss.json 30
$PY $S/rss_sampler.py $O/live.jsonl --interval 10 --duration 600
```

`--runtime-dir` is needed whenever the project path is too long for an AF_UNIX socket path (finding 2 above).
