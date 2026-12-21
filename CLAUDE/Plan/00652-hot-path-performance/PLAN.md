# Plan 00652: hot path performance

**Status**: In Progress
**Created**: 2026-12-08
**Owner**: dev
**Priority**: High
**Themes**: performance
**Recommended Executor**: Sonnet (fixes, TDD), Opus (review of the guard changes)
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Every Claude Code tool call runs a PreToolUse and a PostToolUse hook: bash forwarder, Rust relay, the daemon's event
socket, then the handler chain (97 PreToolUse and 22 PostToolUse handlers in this repository's config). The owner
asked for a measured hot-path push. Phase 0 measured each layer against the running daemon before proposing
anything; raw numbers, method and payloads are in [MEASUREMENTS.md](MEASUREMENTS.md).

Prior work this does not redo: Plan 00154 (research, no Rust rewrite), 00155 and 00156 (per-Bash git fork cached, jq
dropped, init.sh slimmed), 00290 (the relay), 00495 (start-up, sweeps off the chain, start-up budget, Rust helper
assessment). Plan 00495's Rust verdict stands: every hot spot below is a Python or wiring fix, and none is policy
that Rule 1 would forbid compiling anyway.

**Headline**: on a typical Bash tool call the daemon spends about 136 ms (in process, host load 29) re-reading and
re-validating the whole project YAML config, twice, to learn where the scratch directory is. That is about 85% of
the Bash hot path and has nothing to do with the command being judged.

## Phase 0 breakdown (measured)

Host load average 29 to 45 on 16 cores throughout; compare rows, not absolutes. p50 ms.

| Layer                                                   | Bash pre | Bash post | Edit    | Write 4 KB | Read |
| ------------------------------------------------------- | -------- | --------- | ------- | ---------- | ---- |
| Whole hook as Claude Code runs it (forwarder and relay) | 168      | 146       | 35      | 96         | 25   |
| Forwarder floor (bash start, relay block, exec)         | 11       | 13        | 10      | 12         | 12   |
| Daemon over the socket (no forwarder)                   | 162      | 119       | 21      | 83         | 9.5  |
| `process_request` in process                            | 86       | 74        | 12      | 52         | 4.3  |
| of which the handlers                                   | 82       | 71        | 8.1     | 48         | 1.9  |
| of which the slowest handler                            | 68 (1)   | 68 (2)    | 3.4 (3) | 40 (3)     | 0.45 |

(1) `scratch-cap-guard`, (2) `scratch-inventory-refresher`, (3) `block-secret-file-read`. The Python transport
fallback (`--no-relay`) costs 340 to 480 ms per hook on this host; it only runs when the relay is missing.

## Hot spots, ranked by expected saving per tool call

| #   | Hot spot                                                                                                                                                                                                                   | Measured cost                                                                                     | Expected saving                                                |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| H1  | `utils/scratch_dir_creation.scratch_roots` calls `Config.load_or_default` (97 ms: YAML parse and full pydantic validation) from `scratch_cap_guard.matches` and `scratch_inventory_refresher.matches`, on every Bash event | 68 ms PreToolUse plus 68 ms PostToolUse per Bash call                                             | about 135 ms per Bash call (`load_config_cached` hit: 0.03 ms) |
| H2  | `block-secret-file-read` scans Write and Edit content per token (`_token_mention_judged`, `first_matching_glob` per token), ledger N467                                                                                    | 14 to 16 ms per KB: 16 ms at 1 KB, 40 to 60 ms at 4 KB, 215 ms at 16 KB; Edit 3.4 ms; Bash 2.0 ms | 35 to 55 ms per 4 KB Write, more on larger writes              |
| H3  | The bash forwarder runs before the relay on every hook event                                                                                                                                                               | 10 to 12 ms floor per event, two events per tool call                                             | up to about 20 ms per tool call                                |
| H4  | Daemon-side request handling outside `process_request`: payload decoded, re-encoded and decoded again; the peer's `/proc/<pid>/environ` read twice (hostname, teamchat); executor hop                                      | about 5 ms per event (Read: 9.5 ms over the socket against 4.3 in process)                        | 2 to 3 ms per event                                            |
| H5  | Each Bash handler re-parses the same command: per request 129 `split_unquoted_spans`, 57 `scan_heredocs`, 12 `command_position_view`, 6 `scan_bash_write_targets`                                                          | about 14 ms of Bash handler time outside H1                                                       | 4 to 8 ms per Bash call                                        |
| H6  | `process_request` outside the handlers: `HookEvent` validate and dump, a fresh bounded-dispatch thread per chain, verdict-log append                                                                                       | 2.4 to 4 ms per event                                                                             | 1 to 2 ms per event                                            |
| H7  | `HandlersConfig.validate_handler_dependencies` runs `_to_snake_case` (two `re.sub`) about 6,500 times per config load; 19.5% of all py-spy samples while H1 is live                                                        | about 65% of one 97 ms config load                                                                | daemon start CPU, and any per-event load H1 does not catch     |

## Goals

- A permanent, documented profiling entry point and a CI regression check, so the next hot-path regression is caught
  by the project.
- H1 to H6 fixed, each with a before and after measurement against the Phase 0 method.
- No guard weakened: every fix keeps the handler's existing tests green and adds one that pins the speed-up.

## Non-Goals

- A Rust rewrite or Rust helper (Plan 00495, 00529 rulings stand).
- Removing or disabling a handler to save time.
- The Python transport fallback path (not on the hot path while the relay is installed).

## Tools (owner steer: established tooling, not home-grown)

- **hyperfine**: end-to-end forwarder latency per hook call, warm, many runs, with variance and JSON export for the
  histogram. Not on PyPI (the PyPI `hyperfine` is an unrelated physics library), so Task 1.1 needs a provisioning
  route the owner approves.
- **py-spy**: sampling flame graphs with no code change and low overhead; `record --pid` on the running daemon where
  `ptrace` is allowed, otherwise as the launcher of the in-process benchmark (this container denies `ptrace`).
- **cProfile / pyinstrument**: single-request deep dive with call counts, where py-spy's sampling is too coarse
  (cProfile found the per-request parse counts in H5).
- **CI**: the existing `perf_sweep` marker and its "Performance sweeps" job, with a stored CPU-time baseline, rather
  than pytest-benchmark: no new dependency, and Plan 00495 Task 3.1 proved the CPU-seconds-plus-retry pattern does
  not flake on shared runners, where pytest-benchmark's wall-time comparison would.

## Tasks

### Phase 0: Measure

- [x] ✅ **Task 0.1**: End-to-end per layer, in-process per handler, cProfile and py-spy, Write-size scaling. See
  [MEASUREMENTS.md](MEASUREMENTS.md).

### Phase 1: Permanent dogfood tooling

- [ ] ⬜ **Task 1.1**: `scripts/perf/` entry point (documented in `CLAUDE/Performance/README.md`, section
  "Reproduce"): a standard payload set (`scripts/perf/payloads/`: the seven in MEASUREMENTS.md), a hyperfine run of
  each through `.claude/hooks/<event>` exporting JSON and a latency histogram, a py-spy flame graph of the
  in-process benchmark (and `--pid` when `ptrace` allows), and a cProfile/pyinstrument deep dive of one request.
  The in-process benchmark points the verdict log at a scratch path (MEASUREMENTS.md, "Side effect noticed").
  py-spy and pyinstrument come from PyPI as a dev extra; hyperfine's route (crates.io `cargo install` into
  `untracked/`, or a pinned release binary) is put to the owner, and the entry point falls back to a subprocess
  timer without it. Acceptance: one command reproduces sections 1, 2 and 4 of MEASUREMENTS.md.
- [x] ✅ **Task 1.2**: CI regression check: a `perf_sweep` test that runs the in-process benchmark on the standard
  payloads with the shipped example config and compares per-payload and per-handler CPU time with a stored baseline
  (`CLAUDE/Performance/hot-path-budget.json`), retrying a failing round once, as the start-up budget does.
  Acceptance: passes on main, fails on a planted `Config.load_or_default` in a Bash handler's `matches()`.
  Delivered as `scripts/perf/hot_path_bench.py` (`run` and `check`, cProfile via `--profile`) and
  `tests/integration/test_hot_path_budget.py`; first baseline on the example config in MEASUREMENTS.md section 8.

### Phase 2: Fix (TDD, one branch per hot spot, ranked order)

Each acceptance is the Phase 0 method re-run on one host, baseline and fix interleaved, median.

- [x] ✅ **Task 2.1 (H1)** (numbers in MEASUREMENTS.md section 7): `scratch_roots` and `ScratchCapGuardHandler._caps` read through
  `utils/config_cache.load_config_cached`; then sweep every other `Config.load*` reachable from a PreToolUse or
  PostToolUse `matches()`/`handle()` (candidates: `secret_file_matching.py`, `secret_redaction.py`,
  `session_action_items.py`) and add a test that fails if a full config load runs during a hot-path dispatch.
  Acceptance: both scratch handlers under 0.5 ms on `bash`/`post_bash`; `bash` request p50 down by at least 60 ms
  and `post_bash` by at least 60 ms in process; a config edit still takes effect on the next event.
- [ ] ⬜ **Task 2.2 (H2, closes N467)**: cut the per-token work in the secret-file guard's content scan (one compiled
  alternation of the protected globs instead of `first_matching_glob` per token; skip tokenising content that
  cannot name a protected path). Acceptance: guard under 5 ms at 4 KB and under 20 ms at 16 KB; the guard's whole
  test suite unchanged and green.
- [ ] ⬜ **Task 2.3 (H3)**: measure with hyperfine whether pointing the hook command at the relay directly (socket
  path fixed at install, the bash forwarder kept as `--fallback`) removes the forwarder floor; land it if it does and
  every relay fallback and fail-closed test stays green. Acceptance (restated by the coordinator): wall p50 down by
  at least 5 ms AND client CPU p50 down by at least 5 ms per event on PreToolUse with a Read payload. The original
  8 ms bar exceeded the whole hop: Plan 00658 Phase 1 measured the bash forwarder at 7.4 ms of wall p50 and 7.3 ms
  of client CPU per event, so 8 ms was unreachable by construction. Design (approved): `DESIGN-relay-direct.md` and
  the ruling `JOURNAL/2026-12-11/194243Z-decision-179bee.md`, both under
  `CLAUDE/Plan/00658-plugin-system-design/` on branch `plan/plugin-system-design`. Built as a two-release rollout:
  release N recognises both hook command forms (settings merge, validator, migrator, permission surface) and emits
  the bash form; release N+1 flips `EMIT_RELAY_DIRECT_COMMANDS` (`utils/hook_registration.py`) to emit the relay
  form. Done in release N: relay `--event` mode, both-form recognition, the share of calls through the
  forwarder (printed by `hooks-daemon health` only, not `status`). Measured (local branch `relay-direct`, stub daemon, interleaved n=300, `sh -c`): wall p50 down 5.55 ms
  and CPU p50 down 5.66 ms with `/bin/sh` = dash (bar met); 4.62 ms and 4.65 ms with `/bin/sh` = bash (bar not met
  on bash-as-sh hosts such as Fedora). A host with no relay binary pays 0 ms (dash) to 1.1 ms (bash-as-sh) extra.
  **The bar is missed by about 0.4 ms on this project's own hosts**, which are Fedora, where `/bin/sh` is bash. The
  coordinator ruled that this does not block the N+1 flip: the 5 ms bar was the coordinator's own restatement, and
  a 4.6 ms saving (about 20%) on every call is worth shipping. Review fixes done: `--event` mode now derives the
  daemon root as the untracked dir's parent (matches the forwarder guard), so the PreToolUse timeout deny names a
  working restart on both a client install and a self-install; a test pins that the legacy-command check accepts the
  relay form. Release N+1 wiring done: every settings writer now builds and passes a per-event
  `RelayDirectSpec` (`install/relay_direct_specs.py`: untracked dir relative from the install layout, timeout from
  `forwarder_generator.client_timeout_ms`): `cmd_settings_merge` (`run_settings_merge`, fresh install and merge),
  `cmd_reconcile_settings`, and `repair_settings_registrations` (also used by the SessionStart registration
  checker). `install.py` stays stdlib-only and writes the bash form; on the legacy `install.sh` path no settings
  merge follows, which is harmless because the bash form stays valid and the next upgrade converts the file.
  No specs are built (`{}`, bash form kept, no config loaded) while the flag is off, when the project set
  `relay_enabled: false`, or when it set `transport.relay_binary` (the relay-direct command cannot honour a
  configured binary and its exit-127 fallback runs the forwarder with `--no-relay`).
  Upgrade comparison done: `scripts/install/settings_deploy.sh` keeps `cmp -s` as the fast path and, when it
  says "differs", asks `install/settings_equivalence.py` (python, reusing the recognisers that accept both command
  forms) whether the two files differ only in the form of the daemon's own commands; so the relay form, the bash
  form and a mix all count as matching the shipped bash-form template (no warning, no backup), while any real
  difference still warns and backs up. Without an interpreter the check is unavailable and the answer stays
  "differs", the old verdict.
  Left open for N+1: flip `EMIT_RELAY_DIRECT_COMMANDS` to True (one line), only after Task 2.3a; Task 2.3b
  before the flip too. Independent review of 345da8704: `subagent-reports/261212-relay-direct-review-peer.md`.
- [x] ✅ **Task 2.3a (review F1, blocks the N+1 flip)**: the settings command can run the forwarder twice. In
  `--event` mode a connect failure makes the relay exec the `--fallback` forwarder, so the forwarder's exit code
  becomes the relay's; if that run ends in 126 or 127 after reading stdin, the command's `case $rc in 13|126|127`
  runs the forwarder again with `--no-relay` on an empty request. A test that fails first: a fallback script that
  reads stdin and exits 127 runs exactly once. Decide here on the reviewer's proposal (do not exec on connect failure;
  exit a reserved code such as 14, "connect failed, stdin unread", and widen the case to `13|14|126|127`), against
  keeping the exec, and record the decision in the journal.
  Done: the reviewer's proposal taken. `--event` mode with `--fallback` exits 14 on connect failure and never execs;
  the case is `13|14|126|127` (14 runs the forwarder without `HOOKS_DAEMON_RELAY_UNUSED`, which only 13|126|127 set); socket-path calls still exec. Test `test_relay_direct_fallback_runs_once.py`; decision
  in the journal (2026-12-12 `decision` entry).
- [x] ✅ **Task 2.3b (review F2-F4)**: F2: `validate_hook_commands` accepts the relay form only for relay-eligible
  event keys (not Stop, WorktreeCreate or StatusLine). F3: a legacy-socket call with no peer is counted as UNKNOWN,
  not dropped, and the docstring says a `HOOKS_DAEMON_RELAY_DAEMON_ROOT` leaked into Claude Code's own environment
  counts direct calls as forwarder (or the value is checked against this daemon's root). F4: `utils/settings_repair`
  imports `install.relay_direct_specs` inside the function, so `utils` no longer depends on `install` and the
  flag-off path loads no config. Each with a failing test first.
  Done: F2 the validator accepts the relay form only for relay-eligible keys. F3 a legacy-socket call with no peer pid
  was already counted (as forwarder, since the socket names the path; pinned by a test), the leaked-root-marker limit
  is documented, not checked (a spelling mismatch would miscount real forwarder calls). F4 lazy import plus an AST test.
- [x] ✅ **Task 2.4 (H4)**: hand the parsed payload to the controller without the encode and decode round trip; read
  the peer's environment once per connection. Acceptance: the socket-minus-in-process gap for `read` halved. Done,
  acceptance not met: both steps removed, 0.06 ms CPU saved per `read` (0.14 ms per 16 KB Write) of a gap of about
  5 ms; the rest is the connection and the executor hop (MEASUREMENTS.md section 11).
- [x] ✅ **Task 2.5 (H5)**: memoise the pure shell-parsing helpers for one request (keyed by the command string), so
  each distinct input is parsed once. Acceptance: per-request call counts from section 5 at most one per distinct
  input; `bash` handler time outside H1 down by at least 30%. Done: `bash` request 14.17 to 8.00 ms CPU, handler
  time down 49% (MEASUREMENTS.md section 10).
- [ ] ⬜ **Task 2.6 (H6, H7)**: reuse a dispatch thread instead of starting one per chain if the timeout contract
  holds; cache `_to_snake_case`. Acceptance: `read` request p50 down by at least 1 ms; one config load at least 40%
  cheaper. H7 done: one config load 61.35 to 25.73 ms CPU (MEASUREMENTS.md section 9); H6 open.
- [x] ✅ **Task 2.7 (hot spot 2)**: cache `load_meta_worktree_spec` per config file, keyed by checkout plus resolved
  path plus `(st_mtime_ns, st_size, st_ino, st_ctime_ns)`, bounded to 8, locked, frozen spec. A new cache in
  `utils/git_repo.py`, because `config_cache` holds the fully validated `Config`, which would let an unrelated bad block
  hide the meta branch. A file stamped within a 2 s racy window of now is never reused (git's racy-clean rule), only a
  regular file counts (`S_ISREG`), the parse uses the libyaml helper `safe_load_yaml`, and a stat error other than
  ENOENT, ENOTDIR, EBADF or ELOOP re-raises so the caller fails closed (as `Path.is_file` did). Staleness tests
  simulate a coarse filesystem through the `_stat_config` seam. Done: destructive_git deny of a `git reset --hard` payload (200 fresh events, in process) p50
  141.2 to 1.09 ms, p95 189.7 to 1.18 ms; `load_meta_worktree_spec` cold 139.4 ms, warm 138.5 to 0.054 ms.
- [ ] ⬜ **Task 2.8 (hot spot 3)**: the secret-file guard's link scan re-checks every directory under the checkout on
  a recursive search command (about 410 ms per `find .` over 36,127 directories, near the 2 s verify deadline under
  load). Profiled and recorded in [HOTSPOT3-FINDING.md](HOTSPOT3-FINDING.md): a plain Bash command costs about
  2.2 ms with no single hot spot, and the cheap prototypes save 8 to 11%, so none is landed. Acceptance (revised
  2026-12-12, coordinator-approved; the reason is in the journal): a link-following recursive read rooted below the
  project root costs in proportion to its own subtree, with a `src/` read under 5 ms on this checkout. A read rooted
  at the project root is no slower than today. The guard's whole test suite stays unchanged and green, and every
  test in the design's section 4 passes.
  - Frozen: the inotify watch index (branch `perf-secret-link-index`, tip `06161d9a4`, not merged). It met the
    target, but two independent security reviews each found a path that lets a protected link through. The first
    ([report](subagent-reports/261212-security-review-link-watch.md)) found a directory recreated while still held
    open was never re-watched; that was fixed. The second
    ([report](subagent-reports/261212-security-review-2-link-watch.md)) found a root reached through a symlink into
    an overlay, and a mount landing between the mount-table read and the poll's open. Under the coordinator's stop
    rule (a slower guard is acceptable, a leaky one is not) the full scan stays. The code, the benchmark
    and both reviews' leak reproductions are kept on `origin/perf-secret-link-index` at `6956217b3`, under
    `CLAUDE/Plan/00652-hot-path-performance/evidence/task-2-8-watch-index/` (scratch drivers, not held to the code
    tier, so they are not carried onto main).
  - [ ] Design for a correct-by-construction narrowing: [DESIGN-hotspot3-narrowing.md](DESIGN-hotspot3-narrowing.md).
    Design security review: SAFE WITH CONDITIONS
    ([report](subagent-reports/261212-security-review-3-narrowing-design.md)); its conditions are folded into the
    design as requirements R1 to R4 with their required tests. Re-review of the amended design: PASS WITH EDITS
    ([report](subagent-reports/261212-security-review-4-amended-design.md)); its edits E1 to E5 are applied. The
    implementation follows the guard fix and lands after v3.80.0.
  - [x] ✅ C9 (the constant-factor trim) landed for GitHub #1001 in v3.80.13: a listing's shape is checked when it is
    made, not on every verify, and the loop is leaner. About 15% off a whole verify, held to a differential test
    against a fresh walk (`tests/unit/utils/test_link_index_verify_cost_1001.py`). C1 and C2 are planned for v3.80.14.

### Phase 3: Re-baseline

- [ ] ⬜ **Task 3.1**: re-run Task 1.1 on main after Phase 2, record before and after in
  `CLAUDE/Performance/BASELINE.md` and the README's measured results; refresh `hot-path-budget.json` from the new
  numbers.

## Success Criteria

- [ ] A typical Bash tool call (pre plus post) spends under 25 ms in the daemon in process, from 160 ms in Phase 0.
- [ ] A 4 KB Write's PreToolUse is under 15 ms in process, from 52 ms.
- [ ] `scripts/perf/` reproduces MEASUREMENTS.md, and the `perf_sweep` check fails on a planted slowdown.
- [ ] Every Phase 2 task has before and after numbers in this plan.
- [ ] Client-visible changes have release notes in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/`).

## Delivery & Milestones

<!-- Curated milestones + delivery commit hashes only (git is the SSoT for
     "when" — do not add dates). The blow-by-blow activity log lives in
     JOURNAL/YYYY-MM-DD/<entry>.md — see CLAUDE/PlanJournalling.md. -->

- Phase 0 measured and the plan filed.
