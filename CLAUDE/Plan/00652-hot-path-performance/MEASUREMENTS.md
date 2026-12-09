# Plan 00652 Phase 0: raw measurements

Measured against the running daemon in `/workspace` (not restarted by this plan; another session restarted it
once during the run), main at `33ee31764`. Host: Linux aarch64, 16 cores, Python 3.13 venv. **Host load average was
29 to 45 throughout** (other agents' work), so absolute wall times are inflated; compare rows with each other, and
re-measure the baseline on the same host before and after each fix.

The live config registers 97 PreToolUse and 22 PostToolUse handlers. The transport is the Rust relay (Plan 00290).

## Payloads

Hand-built, each marked `synthetic_source: manual-probe` so the verdict log files them as probe traffic.
Kept in the worktree's `untracked/scratch/perf-hotpath/` (not committed); Task 1.1 moves a standard set into
`scripts/perf/payloads/`.

| Name        | Event       | Tool  | Shape                                                        |
| ----------- | ----------- | ----- | ------------------------------------------------------------ |
| `bash`      | PreToolUse  | Bash  | `git status --short`                                         |
| `edit`      | PreToolUse  | Edit  | one-line edit of `src/.../core/chain.py`                     |
| `write4k`   | PreToolUse  | Write | 4 KB of Python (head of `core/router.py`) to a scratch `.py` |
| `write1k`   | PreToolUse  | Write | 1 KB, same source                                            |
| `write16k`  | PreToolUse  | Write | 16 KB, same source                                           |
| `read`      | PreToolUse  | Read  | `src/.../core/chain.py`                                      |
| `post_bash` | PostToolUse | Bash  | the `bash` call with a one-line `tool_response`              |

## 1. End to end, per layer (fresh process or connection per sample)

Script: `bench_e2e.py`, 20 interleaved rounds, all layers of one payload back to back. ms.

- `floor_bash`: the real forwarder with `HOOKS_DAEMON_RELAY_BINARY=/usr/bin/true` (bash start, forwarder parse, exec).
- `fwd_relay`: `bash .claude/hooks/<event>`, exactly as Claude Code runs it (the relay hot path).
- `relay_direct`: the `hooks-relay` binary run directly on the event socket.
- `socket_py`: one connect, send, half-close, read from an already-running Python process (daemon side only).
- `fwd_python`: the forwarder with `--no-relay` (init.sh and the Python transport, the fallback path).

| Payload     | floor_bash p50 | fwd_relay p50 / p90 | relay_direct p50 | socket_py p50 / p90 | fwd_python p50 |
| ----------- | -------------- | ------------------- | ---------------- | ------------------- | -------------- |
| `bash`      | 11.4           | 168.1 / 239.0       | 149.8            | 162.0 / 198.2       | 438.6          |
| `edit`      | 10.3           | 34.7 / 53.5         | 25.1             | 21.1 / 39.5         | 342.6          |
| `write4k`   | 11.9           | 96.4 / 133.2        | 88.2             | 83.2 / 135.0        | 479.5          |
| `read`      | 11.7           | 25.3 / 45.1         | 17.3             | 9.5 / 30.2          | 375.9          |
| `post_bash` | 12.5           | 146.0 / 242.4       | 133.3            | 119.1 / 201.6       | 442.9          |

Reading it: the forwarder's own cost (bash start, the relay-path block, exec) is the 10 to 12 ms floor; the relay
process adds a few ms over a bare socket; everything else is the daemon. A typical Bash tool call pays the
`bash` and `post_bash` rows together: about 314 ms p50 on this loaded host.

## 2. In process: request total and per handler

Script: `bench_inproc.py`. Builds a controller from `/workspace`'s config exactly as `cmd_start` does (deferred
start-up work never run), wraps every PreToolUse and PostToolUse handler's `matches()` and `handle()` in a timer,
5 warm-ups then 40 requests through `DaemonController.process_request`. Load average 29. ms, median.

| Payload     | Request p50 | Sum of handler medians | Rest (framework) | Top handlers                                                                                                                     |
| ----------- | ----------- | ---------------------- | ---------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `bash`      | 86.26       | 82.12                  | 4.1              | scratch-cap-guard 68.04; block-secret-file-read 2.03; project-containment 1.07; write-protected-paths 1.02; destructive-git 0.80 |
| `edit`      | 11.70       | 8.09                   | 3.6              | block-secret-file-read 3.43; sensitive-content 0.59; branch-pool-pressure 0.43; error-hiding 0.39                                |
| `write4k`   | 51.78       | 48.16                  | 3.6              | block-secret-file-read 39.68; comment-changelog 1.69; security-antipatterns 1.19; sensitive-content 1.15                         |
| `read`      | 4.29        | 1.85                   | 2.4              | branch-pool-pressure 0.45; block-secret-file-read 0.32; usage-pause-tool-gate 0.26                                               |
| `post_bash` | 73.65       | 70.95                  | 2.7              | scratch-inventory-refresher 67.57; plan-fact-check-feed 0.92; validate-eslint-on-write 0.59                                      |

The "rest" is `process_request` outside the handlers: the `HookEvent` model validate and dump, the fresh bounded
dispatch thread per chain, the verdict-log append and the response build.

## 3. Why scratch-cap-guard and scratch-inventory-refresher cost 68 ms

cProfile of the `bash` request (40 calls): `scratch_cap_guard.matches` -> `utils/scratch_dir_creation.scratch_roots`
-> `Config.load_or_default` -> `Config.load`: the whole project YAML is read, parsed and validated by pydantic on
every Bash event, before the handler knows whether the command creates a directory at all.
`scratch_inventory_refresher.matches` calls the same `scratch_roots` on every PostToolUse Bash. Inside the load,
`HandlersConfig.validate_handler_dependencies` dominates: 261,640 `_to_snake_case` calls (523,280 `re.sub`) per 40
loads, about 6,500 per load.

`bench_micro.py`, median of 30:

| Call                                                  | ms     |
| ----------------------------------------------------- | ------ |
| `Config.load_or_default(<project config>)`            | 96.59  |
| `utils/config_cache.load_config_cached` (a cache hit) | 0.0332 |
| `scratch_roots(/workspace)`                           | 99.66  |

`utils/config_cache.py` exists for exactly this (mtime and size keyed, thread-safe); `scratch_roots` and
`ScratchCapGuardHandler._caps` do not use it.

## 4. Sampling profile (py-spy)

`py-spy record --rate 250 --format raw` around `bench_inproc.py 150` over `bash`, `write4k`, `edit`, `post_bash`
(py-spy cannot attach to the running daemon here: `ptrace` is denied in this container, `Permission denied (os error 13)`, so it launches the benchmark instead). 36,000 samples; inclusive share of all samples:

| Frame                                          | Share |
| ---------------------------------------------- | ----- |
| `HandlerChain._execute_handlers_body`          | 67.8% |
| `scratch_roots`                                | 41.9% |
| `Config.load_or_default`                       | 41.6% |
| `HandlersConfig.validate_handler_dependencies` | 27.7% |
| `..._to_snake_case`                            | 19.5% |
| `safe_load_yaml`                               | 13.1% |
| `secret_file_matching._token_mention`          | 8.3%  |
| `path_exclusion.first_matching_glob`           | 3.3%  |
| `verdict_log.append_verdicts`                  | 1.3%  |
| `shell_segmentation.split_unquoted_spans`      | 1.1%  |

The remainder of the 100% is controller build and warm-up. A flame graph of the `bash` payload alone is
`pyspy-bash.svg` beside the scratch fixtures.

## 5. Repeated shell parsing on one Bash request

From the cProfile of 40 `bash` requests, per request: `command_position_view` 12 calls, `scan_bash_write_targets` 6,
`scan_heredocs` 57, `split_unquoted_spans` 129, `known_variables` 15. Each handler re-parses the same command
string; the non-scratch handlers on a Bash event sum to about 14 ms.

## 6. Secret-file guard against Write size

`bench_inproc.py 20` over three Write sizes, load average 47 (higher than section 2, so `write4k` reads 59.6 ms
here against 39.7 ms there). ms, median.

| Payload    | Request p50 | `block-secret-file-read.matches` | Guard per KB |
| ---------- | ----------- | -------------------------------- | ------------ |
| `write1k`  | 33.30       | 16.11                            | 16.1         |
| `write4k`  | 79.44       | 59.56                            | 14.9         |
| `write16k` | 267.66      | 215.46                           | 13.5         |

Linear in the size of the content, and over the 100 ms Rule 0(a) budget from about 7 KB on this host.
`_script_content_mention` -> `iter_protected_mentions` -> `_token_mention_judged` per token (11,680 tokens per 40
`write4k` requests, about 290 per request), each calling `path_exclusion.first_matching_glob`. This is ledger N467
(Plan 00474), still open.

## 7. Task 2.1 (H1) before and after

`bench_inproc.py 30` over `bash` and `post_bash`, same host, back to back, load average 57 (so absolute values are
inflated against section 2). Before: `/workspace/src` (unfixed main). After: this worktree's `src` with
`scratch_roots` and `ScratchCapGuardHandler._caps` reading through `utils/config_cache.load_config_cached`. ms, median.

| Payload     | Metric                        | Before | After |
| ----------- | ----------------------------- | ------ | ----- |
| `bash`      | `scratch-cap-guard.matches`   | 109.4  | 1.10  |
| `bash`      | request p50                   | 144.3  | 45.9  |
| `post_bash` | `scratch-inventory-refresher` | 134.6  | 1.02  |
| `post_bash` | request p50                   | 160.2  | 22.1  |

Saving per Bash call (pre plus post): about 240 ms at this load, about 135 ms at the load of section 2. The two handlers
still show about 1 ms because the command parse in `creates_directory_under` now dominates (H5). The sweep of other
`Config.load*` calls reachable from a PreToolUse or PostToolUse chain found none: `secret_file_matching` loads once
and latches (`resolve_configured_patterns`), its other two loaders run only at snapshot write and strict-check
time, and `session_action_items` is SessionStart only.

## 8. Task 1.2: the stored baseline (example config)

`scripts/perf/hot_path_bench.py run --rounds 15` over a throwaway project carrying `.claude/hooks-daemon.yaml.example`,
load average 46 on 16 cores. Median CPU ms per request; the budget in `CLAUDE/Performance/hot-path-budget.json`
leaves about three times this for a slower CI runner.

| Payload     | Request CPU | Slowest handler                  |
| ----------- | ----------- | -------------------------------- |
| `bash`      | 13.10       | block-secret-file-read 2.07      |
| `edit`      | 5.75        | block-secret-file-read 1.24      |
| `post_bash` | 4.06        | scratch-inventory-refresher 0.78 |
| `read`      | 3.04        | block-secret-file-read 0.33      |
| `write1k`   | 12.43       | block-secret-file-read 7.09      |
| `write4k`   | 41.22       | block-secret-file-read 34.46     |
| `write16k`  | 108.75      | block-secret-file-read 99.68     |

## 9. H7: config-key conversion cached

`Config.load_or_default` of this repository's `.claude/hooks-daemon.yaml` (2,073 lines), median CPU of 30 after one
warm-up, same host and load, back to back. `validate_handler_dependencies` now shares the registry's
`_to_snake_case`, which is `functools.cache`d (a pure function of a class name, so nothing config-dependent is
cached).

| Metric                | Before | After |
| --------------------- | ------ | ----- |
| One config load (CPU) | 61.35  | 25.73 |

58% cheaper (acceptance: at least 40%). This is daemon start and every `load_config_cached` miss; the Bash hot
path no longer loads the config per event since H1.

## 10. H5: one parse per distinct input per request

`scripts/perf/hot_path_bench.py run --rounds 15` over a throwaway project carrying the example config, before and
after on the same host, back to back, load average about 45 on 16 cores. Median CPU ms. The pure shell helpers
(`split_unquoted_spans`, `split_unquoted`, `scan_heredocs`, `known_variables`, `strip_quoted_heredoc_bodies`,
`strip_message_bodies`, `segment_command_chain`, `command_position_view`, `_segment_spans`, `command_words`,
`simple_commands`, `git_invocations`, `scan_bash_write_destinations`) are memoised by `utils/request_memo.py` for
the length of one chain run only; a mutable result is handed out as a copy.

| Payload     | Request CPU before | after | Handler sum before | after |
| ----------- | ------------------ | ----- | ------------------ | ----- |
| `bash`      | 14.17              | 8.00  | 11.64              | 5.96  |
| `post_bash` | 4.24               | 3.55  | 2.15               | 1.68  |

`bash` handler time down 49% (acceptance: 30%). cProfile of 23 `bash` requests, per request: `split_unquoted_spans`
93 calls to 11 real runs, `command_position_view` 10 to 4. Verdict equivalence:
`tests/integration/test_request_memo_equivalence.py` runs 43 events through two controllers, one with the memo
scope replaced by a no-op, and every response is identical.

## 11. H4: one decode and one environment read per event-socket request

Two steps came out of `_handle_event_client`: the `json.dumps` of the envelope and the `json.loads` of it again
in `_process_request` (which now takes the decoded envelope), and the second `/proc/<pid>/environ` read (one read
now serves the hostname and teamchat stamps). Median CPU of each removed step, 2,000 runs, this host:

| Payload    | dumps and loads removed | environ read removed | Saved per event |
| ---------- | ----------------------- | -------------------- | --------------- |
| `read`     | 0.010 ms                | 0.052 ms             | 0.06 ms         |
| `bash`     | 0.010 ms                | 0.052 ms             | 0.06 ms         |
| `write4k`  | 0.035 ms                | 0.052 ms             | 0.09 ms         |
| `write16k` | 0.092 ms                | 0.052 ms             | 0.14 ms         |

Socket path, daemon side only: a stub controller behind `_handle_event_client` on a real Unix socket, one connect,
send, half-close and read per sample, 1,000 samples after 50 warm-up, three runs each, median wall ms (load about
40): `read` 1.47 to 1.50 before, 1.31 to 1.41 after; `write16k` 1.59 to 1.86 before, 1.47 to 1.62 after.

Acceptance (socket-minus-in-process gap for `read` halved) is NOT met by this change: what it removes is about
0.06 ms of a gap measured at about 5 ms. The rest of the transport floor (about 1.4 ms with no handlers at all) is
the connection itself and the executor hop, outside H4's two named steps. Verdict equivalence:
`tests/unit/daemon/test_event_socket_single_decode.py` sends every standard payload through both forms and
compares the responses and the request the controller saw.

## Tools

- py-spy 0.4.4 and pyinstrument 5.1.4, installed from PyPI into a throwaway venv under the worktree's `untracked/`.
- hyperfine is NOT on PyPI: the PyPI package named `hyperfine` (0.1.3) is an unrelated physics library that pulls
  in jax, scipy and pandas. It was installed by mistake and the venv rebuilt without it. The end-to-end table above
  is from `bench_e2e.py` (subprocess timing); Task 1.1 provisions the real hyperfine.
- cProfile (stdlib) for the per-request deep dive.

## Side effect noticed

`bench_inproc.py` builds a second controller on the same project, so its verdict-log trim raced the live daemon's
once (`verdicts.jsonl.retain.tmp` vanished under it; logged, no failure). Task 1.1's harness must point the verdict
log at a scratch path.
