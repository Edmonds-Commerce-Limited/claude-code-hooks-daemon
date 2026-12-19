# Performance

The durable hub for daemon performance work. This is a **recurring** area — new
measurements, tuning waves, and decisions land here over time. One source of
truth for: what the numbers are, what the budget is, what's on the backlog, and
which plans have touched it.

**Prime directive**: meaningful performance improvements **without any loss of
functionality or stability**. Every tuning change ships with tests proving
behaviour is unchanged; the daemon-restart and full-QA gates stay green.

## Theme tagging

Performance plans carry a `**Themes**: performance` header line so they can be
found across the plan tree (`grep -rl 'Themes:.*performance' CLAUDE/Plan`). This
hub is the curated index; the `Themes:` line is the queryable tag. (Kept as a
lightweight in-repo convention rather than GitHub issue labels so plans remain
the single source of truth with the full plan-QA lifecycle; revisit if external
contributor triage ever becomes the primary mode.)

## Decision framework (from Plan 00154)

Do not optimise on instinct. Hooks are human-gated and model-paced, so overhead
is only a problem when it crosses a budget:

- **Rule 0 — budget before benchmarks.** A cost matters only if (a) a single
  event exceeds ~100 ms p95 for typical payloads, (b) aggregate hook overhead
  exceeds ~1% of median tool-turn latency, or (c) background CPU (status line)
  exceeds ~10% of one core. Measure on the *complaining* hardware.
- **Rule 1 — never compile policy.** Handlers/strategies stay readable Python,
  unconditionally. Client-side introspectability is the product.
- **Rule 2 — compile only policy-free layers, only on evidence** (transport
  forwarder; at most a regex engine behind declarative pattern tables), and only
  after the free Python/bash win has landed and re-measurement still shows a
  budget violation.
- **Rule 3 — quantify both sides.** ms saved × events/hour on real telemetry vs
  named costs (binary matrix, supply-chain surface, second toolchain). Under a
  few seconds saved per user-hour loses to the distribution tax automatically.

## Baseline (measured, Plan 00154)

See [BASELINE.md](BASELINE.md) for the full measured baseline and how to
reproduce it. Headline p50 figures:

| Surface                                              | Measured             | Where the time goes                                                                                                                                                |
| ---------------------------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| PreToolUse event, end-to-end                         | ~45 ms               | daemon side 1.8 ms (4%); rest is forwarder process spawns                                                                                                          |
| — bash forwarder spawns                              | ~43 ms               | `jq` ~22-24 ms, `python3` transport ~19-21 ms, `init.sh` source ~13 ms, bash ~2 ms                                                                                 |
| — daemon dispatch (socket+JSON+pydantic+38 handlers) | 1.8 ms               | ~1.4 ms of it is one handler forking `git remote` per Bash event (T1); re-measured in Plan 00495 at 7.4 ms (47 handlers) to 10.2 ms (80 handlers), see BASELINE.md |
| Status-line render (daemon side)                     | 15.75 ms             | ~5 git forks per render (T4)                                                                                                                                       |
| Content scanners                                     | ~48 µs/KB (security) | 74% of daemon CPU under load is `re.search` (T5)                                                                                                                   |
| RSS (fresh) / cold restart                           | 51 MB / 1.26 s       | one-off per session/upgrade                                                                                                                                        |

Plan 00495 re-measured the daemon start at 1.0-1.1 s CPU (it had grown to 2.5 s) and the dispatch and scanner costs
above; the figures are in [BASELINE.md](BASELINE.md).

**Takeaway**: the Python daemon is not the cost. The forwarder's per-event
process spawns are. No Rust rewrite is justified; the free Python/bash wins
below beat any daemon rewrite's ceiling. (Plan 00495 found one exception to
"the daemon is not the cost": the secret-file guard's scan of Write content,
see [RUST-HELPERS-ASSESSMENT.md](../Plan/Completed/00495-performance-improvement-programme/RUST-HELPERS-ASSESSMENT.md).)

## Start-up budget

Set by Plan 00495 from its Phase 1 profile and the post-fix re-measurement. The owner's complaint was the status bar
taking a long time to appear when a session starts; the status bar waits on the daemon's start, so the budget is on that.

| Budget                                                         | Value                 | Basis                                                                                                                                                                                                                                                           |
| -------------------------------------------------------------- | --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Status bar shows output after a cold session start             | 1 s                   | Phase 1: up to 15 s and then "DAEMON FAILED". The forwarder now asks for a non-blocking start with a 1 s deadline and prints a loading line (measured 0.21-0.46 s cold)                                                                                         |
| Daemon start CPU before the socket is bound (example config)   | 2 s CPU (median of 5) | Phase 1: 1.0 s at v3.30/v3.40, 2.5 s at v3.68/main. After the Phase 2 fixes: 1.0-1.1 s on a quiet host, 1.4-1.6 s with the host load at 12 on 8 cores (CPU time inflates under contention). 2 s is 20% under the figure the owner reported and clears that load |
| First request answered by a cold daemon (idle host, wall time) | 3 s                   | 1.5 s median after Task 2.5; twice that leaves room for a slower disk. Not gated: wall time flakes under host load, so the CPU line is what is enforced                                                                                                         |

The release step `scripts/release/check_startup_budget.py` (RELEASING.md, Step 8b) reads
`CLAUDE/Performance/startup-budget.json`. Shipped v3.80.4 measures 2.13-2.27 s even on a quiet host (#867), so the gate
is relative: the candidate is measured against the previous release in the same window and fails only when slower by
more than `baseline_margin_seconds`. The 2 s CPU line is reported but advisory (`absolute_blocking`: false); the 2 s
absolute becomes blocking again when #867 lands (v3.80.7). The gate refuses to measure above `max_load_per_core` (0.5:
half a runnable task per core leaves the cores the probe uses unshared, where CPU time starts to inflate). It runs at
release rather than per commit because a sample costs about a CPU-second, and it counts CPU seconds so that other
agents' test runs do not flake it. A round in which the candidate is slower than the baseline by more than the margin is
measured again (`attempts` rounds in all) and the check fails only if every round is, so load noise passes and a real
slowdown does not. The baseline is the latest release tag merged into the candidate's HEAD, never the candidate's own
tag; the margin and the absolute budget are raised only by a decision recorded here with the new measurement, never to
make a failing release pass.

## Hot-path budget

Set by Plan 00652 Task 1.2. `scripts/perf/hot_path_bench.py` sends the standard payloads
(`scripts/perf/payloads/`: Bash pre and post, Edit, Read, and Writes of 1, 4 and 16 KB) through a controller
built the way daemon start-up builds it, and times every PreToolUse and PostToolUse handler's `matches()` and
`handle()` in CPU time. `CLAUDE/Performance/hot-path-budget.json` holds the budget: a median request CPU per
payload, a 5 ms ceiling for any one handler (one full config load costs 20 ms on the measuring host since H7,
so a ceiling of 10 let a planted load slip under it on faster CI hardware), and named overrides for a handler that is known to cost more
(the secret-file guard's Write scan, until Plan 00652 H2 lands).

The `perf_sweep` test `tests/integration/test_hot_path_budget.py` runs it over a throwaway project carrying the
shipped example config, so it runs in CI's "Performance sweeps" job. A failing round is measured again and the
check fails only when both are over, as the start-up budget does. The same test plants a full config load in a
Bash handler's `matches()` and requires the check to name it. The budget is lowered as fixes land; it is raised
only by a decision recorded here with the new measurement.

## Tuning backlog

Ordered by measured impact. Full detail + magnitudes:
[Plan 00154 PYTHON-TUNING.md](../Plan/Completed/00154-daemon-performance-rust-vs-python-research/PYTHON-TUNING.md).

| ID  | Change                                                         | Expected                        | Risk                    | Status                                                                                        | Plan  |
| --- | -------------------------------------------------------------- | ------------------------------- | ----------------------- | --------------------------------------------------------------------------------------------- | ----- |
| T1  | Cache `is_hooks_daemon_repo` (stop per-Bash `git remote` fork) | −1.4 ms/Bash event              | near-zero               | Landed (1076→2.1 µs)                                                                          | 00155 |
| T4  | Status-line git: short per-cwd TTL cache                       | render 10.4 ms → ~4 µs (cached) | low                     | Landed                                                                                        | 00155 |
| —   | Delete broken legacy one-shot `hooks/*.py` package             | correctness                     | low                     | Landed (deleted)                                                                              | 00155 |
| T2  | Drop `jq` from hook wrappers (transport does JSON wrap/unwrap) | −22 ms/event                    | medium (transport)      | Landed (jq-free transport)                                                                    | 00156 |
| T3  | Slim `init.sh` hot path (subshells, mkdir, tr pipelines)       | est. −5-8 ms/event              | medium (edge cases)     | Landed (portable tier, ~1.4 ms/event)                                                         | 00156 |
| T5  | Single-pass/combined-alternation content scanning              | est. 2-5× on ≥100 KB writes     | medium                  | Deferred (only if large writes common)                                                        | —     |
| T6  | `orjson` socket encode/decode                                  | −1-3 ms at MB payloads only     | low (adds compiled dep) | Not recommended                                                                               | —     |
| —   | Compiled transport forwarder (Rust, policy-free)               | 45 → ~3-5 ms                    | high (distribution)     | Landed, default (`relay/hooks_relay.rs`; 4.3 ms p50 against 34.1 ms for the Python transport) | 00290 |

## Waves

- **Wave 1 — [Plan 00155](../Plan/Completed/00155-performance-tuning-wave-1-daemon-side/PLAN.md)** (landed):
  T1 + T4 + legacy-entry deletion. Pure-Python, daemon-side, no transport-contract
  risk, fully unit-testable. Measured results below.
- **Wave 2 — [Plan 00156](../Plan/Completed/00156-performance-tuning-wave-2-drop-jq-slim-init/PLAN.md)** (landed):
  T2 (drop `jq` — the per-event JSON wrap/unwrap moves into the `python3`
  transport every wrapper already spawns) + T3 (portable tier of the `init.sh`
  slim: guarded `mkdir`, one fewer `tr` spawn in the hostname suffix). Touches
  the safety-critical transport; pinned by a new jq-free forwarder guard suite
  (33 tests, broken-`jq` shim on PATH) + init.sh characterization tests, the
  dogfooding/CI-passthrough/stop-hard-block gates, and live probes. The riskier
  T3 spawns (cross-platform `stat`/`date`, the `dirname` walk) were deliberately
  left — marginal gain, real stability risk. Measured results below.

## Measured results (before → after)

Populated as waves land. Re-run the Plan 00154 harness on the same box for
comparability. (Micro-benchmarks below measured in-process on the same box;
`p50`, cold = cache cleared each iteration, cached = warm hit.)

### Wave 1 (Plan 00155)

| Change                    | Cold (before)                 | Cached (after) | Effect                                                                                                                                                               |
| ------------------------- | ----------------------------- | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| T1 `is_hooks_daemon_repo` | ~1076 µs (forks `git remote`) | ~2.1 µs        | forks once per daemon lifetime instead of once per **Bash event** → ~1.07 ms saved per Bash event after the first                                                    |
| T4 status git render      | ~10.4 ms (~4 git forks)       | ~4.0 µs        | under output streaming (~every 300 ms, TTL 2 s) ~85% of renders hit cache → ~10 ms of git-fork CPU churn saved per hit (async render — battery/fan win, not latency) |

Both are safe daemon-side wins: no transport-contract change, handler decision
behaviour unchanged, QA 13/13, coverage 95.6%. The larger typical-event win
(dropping `jq`, T2) landed in Wave 2 below.

### Wave 2 (Plan 00156)

Forwarder-side wins. All numbers measured on the same box; the event-level jq
saving is the p50 `jq` spawn cost the wrapper no longer pays.

| Change                         | Before                         | After                      | Effect                                                                                                                    |
| ------------------------------ | ------------------------------ | -------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| T2 drop `jq` (standard event)  | 1 `jq` spawn/event (~22-24 ms) | 0 (python transport wraps) | ~−22 ms on every latency-path event; the wrap/unwrap now costs µs inside the `python3` process the wrapper already spawns |
| T2 drop `jq` (status line)     | 2 `jq` spawns (wrap + unwrap)  | 0                          | ~−44-48 ms of jq off the async status render (battery/fan, stacks with Wave 1 T4's TTL cache)                             |
| T3 slim `init.sh` (per source) | ~12.46 ms avg                  | ~11.07 ms avg              | ~−1.4 ms/event — guarded `mkdir` + one fewer `tr` spawn in the hostname suffix (portable, bash-3.2-safe tier only)        |

Behaviour is preserved on every path that fires in practice: the request
envelope, the Stop exit-2 contract, the status-line fallback text, and the
CI/daemon-down error responses are all pinned by tests. jq remains a dependency
only for `emit_hook_error`'s pure-error path. The **one** intentional divergence
is a malformed (non-JSON) hook payload — which Claude Code never actually sends:
the old `jq` wrap exited 4, the new transport exits 0 with a payload-specific
advisory (non-Stop) or `decision: block` → exit 2 (Stop, fails closed). Both old
and new fail open for non-Stop, so it is not a block→allow regression; it is now
covered by dedicated tests (Plan 00156 review, findings 1 & 5).

**Measured end-to-end (post-Wave-2 verification).** Re-ran the Plan 00154
`bench_forwarder.sh` harness against the production wrappers (60 iterations, same
box). p50, times the real `.claude/hooks/*` exactly as Claude Code invokes them:

| Scenario                    | Baseline (00154) | Post-Wave-2 (measured p50) | Delta          |
| --------------------------- | ---------------- | -------------------------- | -------------- |
| `pre-tool-use` event, e2e   | ~45 ms           | 32.1 ms                    | ~−13 ms (~29%) |
| `status-line` render, e2e   | ~64 ms           | 33.0 ms                    | ~−31 ms (~48%) |
| `init.sh` source floor      | ~13.2 ms         | 11.3 ms                    | ~−2 ms (T3)    |
| `jq` spawn floor (removed)  | ~22-24 ms        | 19.0 ms                    | no longer paid |
| `python3` transport floor   | ~19-21 ms        | 18.2 ms                    | irreducible    |
| 1 MB Write event (scanners) | —                | 71.2 ms                    | T5 territory   |

The realised event win (~13 ms) is less than the raw jq spawn cost because the
old pipeline overlapped jq with bash/python startup — exactly as Plan 00154
predicted (arithmetic ~28-33 ms; measured 32.1 ms). The status line, which spawned
jq twice, nearly halved. After T2/T3 the irreducible per-event floor is ~2 ms
bash + ~18 ms CPython interpreter start for the transport — the point where the
(policy-free) compiled-forwarder conversation from Plan 00154 would legitimately
begin, and still not yet justified (no budget violation remains).

## Reproduce

Hot path (Plan 00652): run the benchmark on a worktree or a throwaway project, never on a checkout whose daemon
is serving (it writes the project's verdict log, and refuses a project whose daemon is live):

```bash
python scripts/perf/hot_path_bench.py run --project <worktree> --rounds 30 --json out.json
python scripts/perf/hot_path_bench.py run --project <worktree> --only bash --profile bash.pstats
py-spy record -o bash.svg -- python scripts/perf/hot_path_bench.py run --project <worktree> --only bash
python scripts/perf/hot_path_bench.py check --project <throwaway project with the example config>
```

The Plan 00154 harness lives in
[assets/](../Plan/Completed/00154-daemon-performance-rust-vs-python-research/assets/)
(`bench_socket.py`, `bench_components.py`, `bench_forwarder.sh`) with raw
results under `assets/results/`. Method:
[BENCHMARK-METHODOLOGY.md](../Plan/Completed/00154-daemon-performance-rust-vs-python-research/BENCHMARK-METHODOLOGY.md).

## Daemon memory profile (opt-in)

`HOOKS_DAEMON_TRACEMALLOC=1` makes the daemon trace its own allocations
(Plan 00648, GitHub #401). Off by default and free when off. Snapshots go to
`<project>/untracked/tracemalloc/*.snap`: one final snapshot when the daemon shuts
down, and one per interval when `HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS` is a
positive number. Only the newest 10 snapshots the profiler wrote are kept
(`MAX_KEPT_SNAPSHOTS`). A bad value is logged at ERROR and the
daemon starts without the profile. tracemalloc multiplies the daemon's memory,
so never leave it on. Compare two snapshots with
`scripts/measure_daemon_memory.py diff --before A.snap --after B.snap`; the
replayed-session measurement is in
[the plan's growth results](../Plan/Completed/00648-daemon-memory-trim/growth-results.md).
