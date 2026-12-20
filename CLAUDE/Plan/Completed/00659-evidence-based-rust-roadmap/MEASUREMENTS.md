# Plan 00659 measurements (partial: W9 was parked before Phase 1 finished)

These were taken on 2026-12-11 on the `home-lts-dev-vm` container, on aarch64 with Python 3.13.5. A full QA run was
loading the host throughout, with a load average of 6 to 9. Compare rows, not absolute values; Plan 00652's Phase 0
convention applies. The scripts and raw JSON are in [evidence/](evidence/).

## 1. Request CPU per tool call, in process, uninstrumented

Measured with `scripts/perf/hot_path_bench.py run` (Plan 00652) on `origin/main`, using the plan worktree as the
project. Values are p50 milliseconds.

| Payload           | CPU   | Wall  | Slowest handler (CPU)              |
| ----------------- | ----- | ----- | ---------------------------------- |
| Read              | 3.4   | 3.4   | `block-secret-file-read` 0.24      |
| PostToolUse Bash  | 4.1   | 4.1   | `scratch-inventory-refresher` 0.69 |
| Edit              | 7.2   | 7.3   | `block-secret-file-read` 1.11      |
| Bash (PreToolUse) | 10.7  | 10.9  | `block-secret-file-read` 1.85      |
| Write 1 KB        | 15.6  | 15.9  | `block-secret-file-read` 7.49      |
| Write 4 KB        | 46.1  | 46.9  | `block-secret-file-read` 35.2      |
| Write 16 KB       | 120.1 | 121.8 | `block-secret-file-read` 103.0     |

Plan 00652's H1 fix has landed: Bash was 86 ms in its Phase 0 and is now 10.7 ms. The remaining large cost grows
with content size and comes from one handler, `block-secret-file-read`. That is Plan 00652's open H2, niggle N467.

## 2. Per handler: CPU, subprocesses, disk I/O and peak allocation

Measured with [evidence/resource_bench.py](evidence/resource_bench.py) (raw output:
[evidence/run1.json](evidence/run1.json)). It wraps every PreToolUse and PostToolUse handler's `matches()` and
`handle()` and records:

- thread CPU;
- child CPU and the number of `Popen` calls;
- the thread's own io counters;
- peak Python allocation, in a separate pass under `tracemalloc`.

**Calibration:**

- The wrappers add about 180 `/proc` reads per request, so this run's *request* CPU is inflated. Use §1 for
  request CPU.
- Each handler's reads include about 94 bytes over 2 read syscalls, which is the wrapper reading its own io file.
  Only reads above that are real.

**What it shows:**

- **No handler started a subprocess** on any of the seven payloads. Child CPU was 0 throughout.
- **Disk I/O per call is negligible.**
  - No handler wrote anything except `block-secret-file-read` on Write 4 KB, which wrote 860 bytes.
  - No handler read from disk (`read_bytes` 0); every read was served from page cache.
  - Real reads above the calibration baseline: `scratch-unowned-entry` about 390 bytes over 8 syscalls on a Write,
    then `orchestrator-simulate`, `block-unread-overwrite` and `operator-signal-notice` at about 100 bytes each.
- **Peak allocation per handler is small,** except `block-secret-file-read`: 825 KiB on a 16 KB Write, 164 KiB on
  4 KB and 81 KiB on 1 KB. It grows with content size; every other handler stays under 40 KiB.
- **The handlers are cheap except that one.** On a Bash call the 90 PreToolUse handlers sum to about 9 ms of CPU. The
  next slowest after `block-secret-file-read` are `scratch-cap-guard` (0.76), `prevent-destructive-git` (0.59),
  `enforce-project-containment` (0.56) and `write-protected-paths` (0.48).

## 3. Memory

| Measurement                                                       | KiB               |
| ----------------------------------------------------------------- | ----------------- |
| Interpreter alone, before the daemon package is imported          | 17,000            |
| After the controller is built (imports, config, handlers)         | 101,176           |
| Peak RSS during a single tool call, above the pre-call RSS        | under 500         |
| The live daemon after 5h36m of serving this session (RSS / VmHWM) | 179,224 / 203,448 |

Memory is set by what is imported and built at start, about 84 MB. A tool call barely moves it. The live daemon
grew about 78 MB above the freshly built controller over 5.5 hours. Whether that is caches or a leak is unmeasured
(see "Where it stopped").

Build CPU in process was 4.3 s under this load. Issue #457 records about 1.9 s on a quiet host.

## 4. Stage 1: the bash forwarder in front of the relay

Measured with [evidence/forwarder_bench.py](evidence/forwarder_bench.py) (raw output:
[evidence/forwarder.json](evidence/forwarder.json)). It used the live daemon, 50 rounds, and a Read payload.

| Path                          | Wall p50 | Wall p90 | Child CPU p50 |
| ----------------------------- | -------- | -------- | ------------- |
| Forwarder, then relay (today) | 14.5 ms  | 15.9 ms  | 8.1 ms        |
| Relay called directly         | 6.8 ms   | 7.1 ms   | 1.2 ms        |
| `bash -c true` (floor)        | 2.8 ms   | 3.0 ms   | 2.3 ms        |

**The forwarder costs about 7.7 ms wall and 6.9 ms CPU per hook,** so about 15 ms and 14 ms per tool call, since
PreToolUse and PostToolUse each run it. For a Read that is more than half the hook latency. It is also more than
the whole daemon-side request CPU of a Read, Edit or PostToolUse Bash in §1. Stage 1 is the same work as Plan 00652
Task 2.3 (H3).

## 5. An invalid run (kept so nobody repeats it)

[evidence/live_bench.py](evidence/live_bench.py) sent the seven payloads to the live daemon through the relay and
read the daemon's own CPU and io counters ([evidence/live.json](evidence/live.json)). Every payload, including the
16 KB Write, returned in about 3 ms with identical counters, against 120 ms in process. The daemon most likely
answered every request early: the payloads carried a dummy session ID and no transcript. The response bodies were
not captured. **Do not use these numbers.** Re-run with real session fields, and check each response before
trusting it.

## Where it stopped

Done:

- uninstrumented request CPU (§1);
- per-handler CPU, subprocess, I/O and allocation (§2);
- start and idle memory (§3);
- the forwarder cost (§4).

Not done yet:

1. A valid live per-call run (§5), with the daemon's per-call CPU and peak RSS in production.
2. A measurement of the live daemon's growth over time: RSS sampled every hour across a working day, and
   `tracemalloc` snapshots to tell caches from a leak.
3. Handlers that spawn subprocesses on payloads the standard set does not cover: git-touching Bash commands,
   `teamchat whoami` on a cache miss, `gh`, lint and eslint on Write. Their child CPU dwarfs in-process costs when
   they fire, and none of the seven payloads triggered them.
4. Start-up CPU and import breakdown on a quiet host, to compare with #457.
5. The verdict and the roadmap (PLAN.md Phases 2 and 3).
