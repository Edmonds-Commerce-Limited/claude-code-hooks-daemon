# Plan 00658 Phase 1: measurements of an isolated daemon

Roadmap Phase 1 ("Measure first"). This report covers idle memory, latency and RSS over a 500-event burst, disk I/O
per event, and each of these with and without the bash forwarder hop. The numbers are also in
[261211-phase1-measurements.json](261211-phase1-measurements.json). This was measurement only: nothing in `src/`,
`tests/`, `scripts/` or the config changed.

## Machine and build

| Fact            | Value                                                                            |
| --------------- | -------------------------------------------------------------------------------- |
| CPU             | ARM Neoverse-N1, 16 cores, 1 thread per core                                     |
| Arch and kernel | aarch64, Linux 7.3.8-200.fc44.aarch64 (container)                                |
| Python          | 3.13.5 (`/workspace/untracked/venv-workspace-py313-ee75a947`)                    |
| Daemon          | 3.79.0, imported from `/workspace/src` at commit `086a7ad08`                     |
| Relay           | `/workspace/untracked/bin/hooks-relay`, a static binary of 659,808 bytes         |
| Plan worktree   | `plan/plugin-system-design` at `201936071`                                       |
| Host load       | load average 18 to 38 on 16 cores during every run; other agents were running QA |

**The host was heavily loaded.** As in Plan 00659, compare rows, not absolute values. The interleaved latency run
(below) is the fairest comparison between paths, because host-load drift hits all three paths equally.

**Tools.** `strace`, `py-spy`, `perf` and `inotifywait` are not installed. In their place:

- `/proc/<pid>/io`, `/proc/<pid>/stat` and `/proc/<pid>/status`, read from outside the daemon;
- a second, instrumented daemon (run B) with a Python audit hook that counts every file opened for writing or reading,
  every rename, remove, mkdir and subprocess, plus counters wrapped round `os.fsync` and `os.fdatasync`. Every
  `fsync` call in `src/` is a Python `os.fsync`, so the counters see them all;
- a wall-clock sampling profiler in the same daemon, reading `sys._current_frames()` every 2 ms;
- `scripts/perf/hot_path_bench.py --profile` (cProfile, in process) for CPU attribution.

## Method

**Isolation.** Each run starts its own daemon with `--project-root` set to this worktree, and stops it at the end.
That daemon has its own PID file and socket, and its events directory is relocated to
`/tmp/hooks-daemon-0/hooks-daemon-62accf07-c08a72-events` (named in `untracked/events-<host>.location`). The shared
`/workspace` daemon (PID 471) was never sent an event, never restarted and never signalled. After every run, `ps`
showed no leftover bench daemon or relay. Run B's `stop` verb did not recognise the wrapper's command line, so the
bench stopped that daemon by killing its process group (pgid 2762389) and confirmed it was gone.

**Events.** These are realistic PreToolUse payloads with every field Claude Code sends: a UUID-shaped `session_id`;
a `transcript_path` to a 300-line synthetic transcript of Read tool uses; `cwd`; `permission_mode`; and
`tool_use_id`. Each 500-event burst cycles through 10 payloads:

- Read of `README.md`, `chain.py` and `pyproject.toml`;
- Bash `git status --short`, `ls -la`, `git log --oneline -5`, `git diff --stat` and `cat pyproject.toml`;
- an Edit of `chain.py`;
- a Grep.

Every 25th event (4%) is a Bash `git reset --hard HEAD~1`, so the burst exercises the deny path.

**Every response was checked**, unlike Plan 00659 §5. All 20 resets per burst came back `deny` with
`R-GIT-RESET-HARD`. Bash, Edit and Grep allows came back with `additionalContext`, and most Reads came back `{}`.
So the handlers really ran.

**Paths.** There are three:

- **forwarder:** `bash .claude/hooks/pre-tool-use`, the real hook entry, which execs the relay;
- **relay:** `hooks-relay <sock> --fallback <forwarder> --timeout-ms 30000`;
- **socket:** a Python AF_UNIX client that writes the payload, half-closes and reads to EOF.

Run A sends 500 events per path, in sequence, in two rounds. It then runs a 500-event interleaved burst that sends
every event once through each path in rotation, and ends with a 60 s idle tail. Run B (instrumented) does one socket
burst and one forwarder burst.

**Commands** (run from the worktree root). The scripts are committed in
`CLAUDE/Plan/00658-plugin-system-design/evidence/phase1/`. They extend Plan 00659's `forwarder_bench.py` and
`live_bench.py`. Raw outputs go to a scratch directory of the reader's choosing (`O=` below).

```bash
PY=/workspace/untracked/venv-workspace-py313-ee75a947/bin/python
S=CLAUDE/Plan/00658-plugin-system-design/evidence/phase1
O=untracked/scratch/<your-session-dir>/phase1
# Run A: plain daemon (python -m claude_code_hooks_daemon.daemon.cli --project-root . start)
$PY $S/phase1_bench.py . $O/runA --events 500 --rounds 2 --interleave --tail-s 60
# Run B: instrumented daemon (audit hook, fsync counters, 2 ms sampler); dumps in runB-ctl/dump-N.json
$PY $S/phase1_bench.py . $O/runB --instrument $PWD/$O/runB-ctl --events 500 --rounds 1 --paths socket,forwarder --tail-s 10
# The relay's own RSS: a stub socket holds the reply while /proc/<relay>/status is read
$PY $S/relay_rss.py $PWD/$O/relay_rss.json 20
# CPU attribution in process (cProfile)
$PY /workspace/scripts/perf/hot_path_bench.py run --project $PWD --only bash --rounds 40 --profile $O/hot_bash.pstats
```

The original raw outputs (`runA/results.json`, `runB/results.json`, `runB-ctl/dump-{0,1,2}.json`, `relay_rss.json`,
`hot_bash.pstats` and `hot_bash_top.txt`) were in session scratch, which is swept after 24 hours. They are
summarised in this report and its JSON, which are the durable record; a rerun writes new ones under `$O`.

## Results

### 1. Idle memory

| Process                                             | RSS (KiB)    | Notes                                                        |
| --------------------------------------------------- | ------------ | ------------------------------------------------------------ |
| Daemon, settled                                     | **95,980**   | PSS 87,093; anon 85,632; 2 threads; 39 fds                   |
| Relay                                               | not resident | runs once per event; 580 KiB RSS while running (52 KiB anon) |
| bash (the forwarder's interpreter, before it execs) | 2,896        | `bash -c` reading its own status with builtins only          |

The daemon settled 11 s after `start` returned, judged as 10 consecutive 1 s samples with RSS moving under 0.5% and
CPU under 2 ticks. The `start` command took 5.4 s of wall time. The daemon had used 1.41 s of CPU by the time it
settled, under load 33. These figures agree with Plan 00659 §3 (101,176 KiB for the built controller in process).

The wait4 `ru_maxrss` for each spawned client reads about 15,500 KiB for both the relay and the forwarder. That is an
artefact of forking from the Python bench process, not the relay's footprint. The stub-socket reading above is the
real one.

### 2. Latency per event, with and without the forwarder

Client wall time per event, in ms, for 500 events per path:

| Path                    | p50      | p95  | p99   | max   | Client CPU p50 |
| ----------------------- | -------- | ---- | ----- | ----- | -------------- |
| **Interleaved run**     |          |      |       |       |                |
| forwarder then relay    | **22.7** | 72.8 | 158.6 | 259.0 | 8.68           |
| relay direct            | **15.3** | 62.0 | 154.4 | 304.9 | 1.40           |
| socket direct           | **13.8** | 43.5 | 150.1 | 217.9 | none           |
| **Sequential, round 2** |          |      |       |       |                |
| forwarder then relay    | 26.3     | 94.9 | 225.7 | 522.8 | 8.68           |
| relay direct            | 16.2     | 65.4 | 229.8 | 333.0 | 1.40           |
| socket direct           | 14.2     | 58.7 | 176.0 | 361.4 | none           |

The `bash -c true` floor was 3.1 ms of wall time.

**What the hops cost:**

- **The forwarder hop** adds 7.4 ms of wall time at p50 (interleaved) and 7.3 ms of client CPU per event. This
  matches Plan 00659 §4 (7.7 ms wall, 6.9 ms CPU).
- **The relay process** adds 1.5 ms of wall time at p50 over a direct socket client.

**Socket latency by payload (p50 ms, round 2):**

| Payload                   | p50 ms   |
| ------------------------- | -------- |
| Read                      | 6        |
| Grep                      | 8        |
| Edit                      | 11       |
| Allowed Bash              | 14 to 15 |
| `git reset --hard` (deny) | **150**  |

The deny events make up 4% of the burst, so they set every path's p99.

The daemon's own CPU was 16.4 to 18.0 ms per event, from its `stat` ticks over each burst. The bench also ran
`hot_path_bench` in process on the Bash payload. It gave 24.3 ms CPU at p50, against 10.7 ms in Plan 00659 on a less
loaded host. Both numbers are inflated by host load.

### 3. RSS over the bursts

| Point                                                                 | VmRSS (KiB)                  |
| --------------------------------------------------------------------- | ---------------------------- |
| Idle, settled                                                         | 95,980                       |
| After the first 500 events (peak 98,968)                              | 98,960                       |
| Each later 500 (relay, socket, forwarder, relay, socket, interleaved) | +0, +60, +104, +108, +32, +0 |
| After 4,500 events                                                    | 99,264                       |
| After a further 60 s idle (12 samples)                                | 99,264                       |

- **The first 500 events add about 2.9 MiB,** most likely first-touch caches and lazy imports.
- **After that, growth is about 0 to 110 KiB per 500 events.**
- **RSS does not return** over a 60 s idle tail. That is expected of CPython's allocator; this run cannot tell a
  slow leak from caches.
- The peak sampled every 20 ms never exceeded the after-burst value by more than 8 KiB. One extra thread appeared
  after the first burst (2 to 3 threads), and the fd count stayed at 39.

Run B (instrumented) showed the same shape: 98,264 KiB before its first burst, 101,000 KiB after it.

### 4. Disk I/O per event

**Daemon side.** Sequential round 2, socket path, deltas divided by 500 (`/proc/<pid>/io`):

| Counter                 | Per event                  |
| ----------------------- | -------------------------- |
| `wchar`                 | 416 bytes                  |
| `write_bytes`           | 385 bytes                  |
| `syscw`                 | 1.25                       |
| `rchar`                 | 8,134 bytes                |
| `read_bytes`            | 0 (all from page cache)    |
| fsync / fdatasync calls | **0 / 0** (run B counters) |
| renames / mkdirs        | 0 / 0                      |
| Files opened for write  | 2.0                        |
| Files opened read-only  | 5.6                        |

**Where the writes go.** The only file written is `untracked/logs/hooks/verdicts.jsonl`: 500 opens per 500 events,
plus one `os.open` on an fd number, also 500.

**Files read on every event** (500 per 500 events unless noted):

- `/proc/<peer pid>/environ`;
- the session's `context-sidecar/<sid>.usage-paused` and `<sid>.usage-override`;
- `branch-inventory/labels.json` (480);
- two `spend-ledger/.../evacuation_*` records (170 each);
- the transcript (101);
- the `settings*.json` files and `installed_plugins.json` (50 each);
- `/workspace/.claude/hooks-daemon.yaml` (20; see hot spot 2).

**Without the forwarder:** the daemon-side counters are the same on every path (the daemon sees the same bytes).
The clients did no block I/O: `ru_inblock` and `ru_oublock` were 0 for both the forwarder and the relay.

**Subprocesses.** Per 500 events the daemon spawned 11 `git` commands (the branch-pool inventory refresh:
`for-each-ref`, `config --get-regexp`, `rev-list` and others) and one `teamchat whoami`. Child CPU was 50 to 200 ms
per 500 events, so under 0.4 ms per event.

## Top 3 hot spots, by measurement

1. **The bash forwarder hop: about 7.4 ms of wall time and 7.3 ms of CPU on every hook event.**

   - Interleaved p50: 22.7 ms through the forwarder against 15.3 ms for the relay direct, on the same events.
   - Client CPU p50: 8.68 ms against 1.40 ms (wait4 rusage over 500 events per path).
   - It is the largest cost that every event pays. On a Read it is more than the daemon's whole answer time
     (6 ms at p50).

2. **The `git reset --hard` deny path: 150 ms at p50, about 10 times an allowed Bash call.**

   - **Timing:** 150 ms at p50 on the socket path (both rounds), against 14 to 15 ms for allowed Bash calls.
   - **Sampler:** 229 of the busy samples sit under `destructive_git._meta_raw_note` →
     `meta_worktree_raw_git_denial` → `git_repo.load_meta_worktree_spec` → `yaml.safe_load`, about 11% of the burst's
     busy samples from 4% of its events.
   - **Audit hook:** `/workspace/.claude/hooks-daemon.yaml` (107,219 bytes) was opened 20 times in 500 events,
     exactly once per deny.
   - **cProfile:** one `safe_load_yaml` of that config costs 62 ms.
   - **Source:** `load_meta_worktree_spec` (`utils/git_repo.py:924`) re-reads and re-parses the whole config on every
     call, with no cache.
   - This single path sets the p99 of every path in the tables above.

3. **The Bash allow chain: 14 to 15 ms at p50, against 6 ms for a Read.**

   - **cProfile (`hot_path_bench`, Bash payload, CPU ms per handler):**

     | Handler                       | CPU ms |
     | ----------------------------- | ------ |
     | `block-secret-file-read`      | 4.72   |
     | `scratch-cap-guard`           | 1.91   |
     | `enforce-project-containment` | 1.32   |
     | `prevent-destructive-git`     | 1.23   |
     | `write-protected-paths`       | 1.22   |

   - **Sampler:** `secret_file_guard.matches` (realpath of every command token through
     `_realpath_if_resolvable`) has 229 inclusive samples.

   - **Filesystem checks:** a long tail of existence checks repeated on every event:

     - `private_io.make_private_dir` on each verdict append (141 samples);
     - `utils.repository_root` (130);
     - `daemon_restart_verifier._looks_like_the_daemon_repo` (103);
     - `usage_pause_gate`, which reads the sidecars and loads the config (219).

   - **Event loop:** the asyncio loop thread reads `/proc/<peer>/environ` for every event (88 samples,
     `server._read_peer_environ`).

   - **Caveat:** the sampler measures wall time and over-weights calls that release the GIL, such as `stat` and
     `open`. In it, `stat` is 34% of the busy leaf samples; in cProfile it is 2.4% of CPU. Read its filesystem shares
     as "where wall time waits on the kernel", not as CPU.

Not hot by measurement:

- **Disk bytes:** about 400 bytes written per event, no fsync and no reads from the device.
- **Memory per event:** under 0.2 KiB of steady growth per event after the first burst.
- **Child processes:** under 0.4 ms of CPU per event.

## What these numbers mean for Phases 2 to 5

These are statements about the evidence, not recommendations.

- **Phase 2 (plugins):**
  - **Memory baseline:** idle RSS is 95,980 KiB after settling, and the first 500 events add about 2.9 MiB.
    Moving handler groups into plugins can be measured against those two numbers.
  - **Latency baseline:** the socket-direct p50 per payload (Read 6, Edit 11, Bash 15 ms under this load) is the
    dispatch baseline a plugin loader must not move.
- **Phase 3 (Rust pure functions):**
  - **The worst per-event cost found is YAML parsing in Python,** a call to PyYAML with no cache, not computation
    inside a handler.
  - **`block-secret-file-read` is still the slowest handler on Bash,** at 4.72 ms of CPU. That matches the Phase 3
    candidate.
  - The roadmap's own rule (profile, fix the algorithm, then decide) applies to both.
- **Phase 4 (the relay as the core):**
  - **The relay's own cost is small:** 1.40 ms of client CPU, about 1.5 ms of wall time over a raw socket client,
    580 KiB RSS while it runs, and nothing resident when idle.
  - **The bash hop in front of it is five times its CPU** (7.3 ms against 1.40 ms).
  - **Daemon-side work on the socket path is 6 to 15 ms per allowed event** under this load. Any event the relay
    answers alone is measured against that figure.
- **Phase 5 (Python out of the core):** a process with no Python would drop the 85.6 MiB of anonymous memory that is
  the daemon's idle footprint. The relay's 52 KiB of anonymous memory is a lower bound for a Rust process, not a
  prediction.

## Limits of this run

- Host load was 18 to 38. Absolute latencies are inflated, so read the comparisons between rows.
- This was an isolated daemon on a fresh start, not the live daemon after hours of service. Roadmap Task 1.3 (growth
  across a working day) is still open. This run shows only the first 4,500 events.
- No `strace`, so syscall-level counts (`stat`, `openat`) are approximated by the audit hook (opens only) and the
  sampler. A rerun with `strace -c -f` on a host that has it would give exact syscall counts.
- The deny-path cost depends on the size of the main checkout's `hooks-daemon.yaml` (107 KB here). A client project
  with a small config would pay less.
- During its start-up the isolated daemon also ran its relay self-repair in the worktree (`untracked/relay-build`,
  `untracked/bin`). That finished before the settle point.
