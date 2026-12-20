# Plan 00658 Phase 1: Task 1.4 (subprocess-spawning handlers) and Task 1.7 (perf tools with budgets)

Raw numbers: [261213-phase1-tasks-1.4-1.7.json](261213-phase1-tasks-1.4-1.7.json). Tree measured: main `0cae2db25`
(the same code as the installed daemon), extracted with `git archive` into session scratch and committed into a
throwaway repository with an `origin` remote (the daemon refuses a project without one; nothing was fetched), one
staged `.py` change and one staged `.ts` file, so the commit gates had work to do. Host: ARM Neoverse-N1, 16 cores,
Python 3.13.5, load 0.5 to 1.4 throughout. Every daemon was a separate instance with its own socket under
`/tmp/hooks-daemon-0/p658t14`; it was stopped with `cli stop` each time (no signal needed). The live daemon was not
touched; its verdict log was only read.

## Task 1.4: the subprocess-spawning handlers

### Method

- **Static survey**: every `subprocess.run`/`Popen` and `asyncio.create_subprocess_*` call in `src/` on main.
- **In-process trace** (`evidence/phase1/spawn_trace.py trace`): the controller built as daemon start-up builds it
  (217 handler classes, repo config), every handler's `matches()`/`handle()` wrapped so the running handler is known,
  `subprocess.Popen.__init__` and `os.waitpid` patched (reaping through `os.wait4`) so each spawn carries its
  handler, argv, child CPU and wall. 25 payloads, each sent 3 times: send 1 is cold, sends 2 and 3 show any cache.
- **Separate daemon** (`spawn_trace.py daemon`): the same payloads, 4 sends each, to the event's own socket; per
  call the daemon's `cutime+cstime` delta (children's CPU, 10 ms ticks) and its own CPU, read 0.3 s after the reply.
- **Frequency**: the live daemon's verdict log, read-only, `/workspace/untracked/logs/hooks/verdicts.jsonl`,
  2026-12-12T04:43Z to 2026-12-13T03:56Z (a 23.2 h window, 23,518 rows, 9,598 events: 2,968 PreToolUse Bash, 897
  Edit, 234 Write, 377 Stop, 241 UserPromptSubmit, 101 SubagentStop). A row is a handler whose `matches()` returned
  true, so a handler that spawns in `matches()` and then declines leaves no row; where that applies the table gives
  the proxy used. The log is a capped rolling sample, so these are window counts, not lifetime totals.

### Spawn primitives (static, main `0cae2db25`)

| Site                                                                          | Runs                                  | Reached by                                     |
| ----------------------------------------------------------------------------- | ------------------------------------- | ---------------------------------------------- |
| `utils/git_repo.py:399` `run_git`                                             | `git -C <root> ...`                   | 28 handler modules directly, more through core |
| `utils/git_repo.py:451` `run_git_records` (Popen)                             | streamed `git ... -z` listings        | scans (`core/scratch_references.py` git grep)  |
| `utils/git_repo.py:627`                                                       | one `git cat-file --batch`            | plan QA commit gate                            |
| `utils/scan_scope.py:90`                                                      | `git ls-files`                        | protected-file index build                     |
| `utils/teamchat_seat.py:628` (Popen)                                          | `teamchat` (seat probe)               | 8 seat, owner and coordinator handlers         |
| `utils/github_issue_validity.py:119`                                          | `gh`                                  | `github-issue-assignment-guard`                |
| `handlers/post_tool_use/lint_on_edit.py:463`                                  | language linters (`py_compile`, ruff) | `lint-on-edit`                                 |
| `handlers/post_tool_use/validate_eslint_on_write.py:372`                      | eslint                                | `validate-eslint-on-write`                     |
| `handlers/pre_tool_use/staged_lint_gate.py:400`                               | per-language syntax check             | `staged-lint-gate`                             |
| `handlers/session_start/contract_staleness.py:438`                            | `claude --version`                    | `contract-staleness`                           |
| `handlers/session_start/forge_settings_advisor.py:38`                         | `gh api`                              | `forge-settings-advisor`                       |
| `daemon/paths.py:430, 697, 1000, 1093, 3868`                                  | git (path resolution)                 | start-up and path lookups                      |
| `core/release_authorise.py:137`, `core/scratch_archive_pack.py:125, 272, 283` | git, tar                              | CLI commands, not the hook path                |

No handler calls `asyncio.create_subprocess_*`; the only mentions are the secret-file guard's detection tables.

### What fires, what it costs, how often

Child CPU is the reaped children's own CPU per call (trace: rusage per child, warm median; daemon: `cutime+cstime`
delta, 10 ms ticks, confirming). "Cached" means the spawn stops after the first call. The last column is rows times
child CPU per call, over the 23.2 h window.

| Handler (event, trigger)                                                     | Spawns per call (commands)                           | Child CPU per call             | Cached | Rows in window (source)            | Child CPU in window |
| ---------------------------------------------------------------------------- | ---------------------------------------------------- | ------------------------------ | ------ | ---------------------------------- | ------------------- |
| **scratch reference scan** (UserPromptSubmit, every prompt)                  | 1 `git grep -E` for scratch paths                    | **1,850 to 2,390 ms** (daemon) | no     | 241 prompts (UPS events)           | up to ~540 s        |
| `lint-on-edit` (PostToolUse Write/Edit of `.py`)                             | 2 (`python -m py_compile`, ruff)                     | 88 to 97 ms; daemon 100 ms     | no     | no rows; at most 1,086 Write/Edit  | up to ~100 s        |
| `git-context-injector` (UserPromptSubmit)                                    | 1 `git status`                                       | 76 ms                          | no     | 241                                | 18 s                |
| `branch-stop-guard` (Stop)                                                   | 20 to 27 (`show-ref`, `for-each-ref`, `worktree`)    | 48 to 67 ms; daemon 50 ms      | partly | 377                                | 18 to 25 s          |
| `branch-touch-recorder` (PostToolUse Edit/Write/commit)                      | 2 to 3 (`rev-parse`, `check-ignore`, `symbolic-ref`) | 4.5 to 10 ms                   | no     | 1,211                              | 5 to 12 s           |
| **git commit gates** (PreToolUse `git commit`), all together                 | 24                                                   | **223 ms**; daemon 220 ms      | no     | 90 to 107                          | 20 to 24 s          |
| of which `plan-qa-commit-gate`                                               | 6 (`ls-files`, `cat-file --batch`, `diff`, `show`)   | 76 ms                          | no     | 90                                 | 7 s                 |
| of which `staged-lint-gate`                                                  | 3 (`diff`, `python` syntax check)                    | 63 ms                          | no     | 79                                 | 5 s                 |
| of which `conflict-marker-commit-gate`                                       | 6 (`diff`, `check-attr`)                             | 43 ms                          | no     | 107                                | 5 s                 |
| of which `block-sensitive-content`                                           | 3 (`diff`)                                           | 16 ms                          | no     | no rows; ~90 commits               | 1.4 s               |
| of which `guard-config-commit-gate`, `docs-qa-`, `remote-docs-commit-gate`   | 2 each (`show`, `diff`)                              | 8 to 10 ms each                | no     | 90 each                            | 2.5 s               |
| `branch-subagent-stop-guard` (SubagentStop)                                  | 12                                                   | 29 ms                          | no     | 101                                | 3 s                 |
| `block-ancestry-severing-merge` (`git merge` / `git push`)                   | 8 / 15                                               | 18 / 50 ms                     | no     | no rows; 28 merges, pushes unknown | under 2 s           |
| `cleanup-after-merge`, `daemon-sync-after-merge`, `merge-qa-report` (merge)  | 5, 2, 2                                              | 11, 4.7, 4.8 ms                | no     | 14, 28, 28                         | under 1 s           |
| `branch-creation-guard` (`git checkout -b`)                                  | 8                                                    | 21 ms                          | no     | 6                                  | 0.1 s               |
| `branch-pool-pressure-advisor` / `-prompt`                                   | 8 / 1                                                | 20 / 2.4 ms, first call only   | yes    | 8 / 54                             | negligible          |
| `issue-filing-gate` (`gh issue create`)                                      | 2 git (no `gh`)                                      | 5 ms                           | no     | no rows                            | negligible          |
| `branch-sweep` (SessionStart)                                                | 41                                                   | 104 ms                         | no     | 6                                  | 0.6 s               |
| `scratch-sweep`, `guard-config-drift`, `relay-binary-checker` (SessionStart) | 6, 1, 1                                              | 12, 3.8, ~0 ms                 | no     | 6 each                             | negligible          |
| `contract-staleness` (SessionStart)                                          | 1 `claude --version`                                 | 29 ms                          | yes    | no rows                            | negligible          |
| protected-file index build (no handler; first Bash)                          | 4 `git ls-files`                                     | 50 ms, once                    | yes    | once per daemon                    | negligible          |

**Not triggered by these payloads (unmeasured):** `validate-eslint-on-write` (eslint is not installed and it skips
without an `llm:lint` script; 1 row), `github-issue-assignment-guard` (`gh`; 4 rows), the teamchat seat probes
(`host-seat-lane-guard`, `owner-wait-stop-guard`, `auto-continue-stop`, coordinator and owner handlers: the snapshot
holds no seat, so no `teamchat whoami` ran), `ci-state-reading` and `forge-settings-advisor` (`gh`),
`git-hooks-executable-fixer`, the status-line git branch and the worktree-create handler.

### Findings

1. **The largest child cost is not a handler named in the brief.** On the separate daemon, every UserPromptSubmit
   after the first reaped 1.85 to 2.39 s of child CPU (three of three sends, and again in a rerun with a `/proc`
   child logger). The logger shows one `git grep -a -z -o -n -E -e 'untracked/+([.]/+)*scratc...'` (the scan in
   `core/scratch_references.py`) and one `git status` per prompt. The in-process trace did not see the grep, so it
   runs from a daemon-side path the in-process controller does not start; which handler or service triggers it is
   not yet pinned. Over the window's 241 prompts that is up to about 540 CPU-seconds, on a snapshot whose scratch
   tree is tiny. It is a likely contributor to the live daemon's 16 GB of `rchar` (round 2): git grep output is
   read through a pipe.
2. **A `git commit` costs 1.75 s per PreToolUse, and the children are only 0.22 s of it.** In-process, per handler:
   `plan-qa-commit-gate` 1,343 ms CPU, `guard-config-commit-gate` 275 ms, `prevent-destructive-git` 137 ms
   (`hot_path_bench.py` with a git-commit payload, 5 rounds). At 90 commits in the window that is about 140
   CPU-seconds in the daemon itself. Task 3.1-style profiling belongs on the plan QA commit gate first.
3. **`lint-on-edit` is the only per-edit spawn of note**: about 90 ms of child CPU on every Python Write or Edit,
   uncached and on the PostToolUse path. Measured with the snapshot venv's ruff and `py_compile`.
4. **A Stop takes 3.13 s of wall time with 0.07 s of daemon CPU and 0.05 s of child CPU**, on all four sends: a
   fixed wait of about 3 s that is not in any subprocess (the trace saw none that long). Not attributed here.
5. Read, Edit, plain Bash and `git status`/`git log` commands spawn nothing after the first call.

## Task 1.7: perf tools with budgets

### Tools

| Tool                            | What it does                                                                                                                                                        | Tests                                                                                                             |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `scripts/perf/perf_common.py`   | Shared `/proc` readers (status, smaps_rollup, io, stat CPU incl. children, fds), percentiles and summaries, response classifier, relay and main-checkout resolution | `tests/unit/scripts/test_perf_common.py`                                                                          |
| `scripts/perf/percall_bench.py` | `run`: the checked per-call run on a separate daemon, now recording children CPU per call; `check`: a run against `daemon-budget.json`                              | `test_percall_bench.py` (response checks, PID parse, settle rule, summary, budget load and check, CLI exit codes) |
| `scripts/perf/startup_probe.py` | Start-up CPU split and `-X importtime` breakdown for a tree                                                                                                         | `test_startup_probe.py`                                                                                           |
| `scripts/perf/relay_rss.py`     | The relay's RSS against a stub socket                                                                                                                               | `test_relay_rss.py`                                                                                               |
| `scripts/perf/rss_sampler.py`   | Read-only RSS, PSS and io sampler; injectable `/proc`, clock and sleep                                                                                              | `test_rss_sampler.py`                                                                                             |

102 tests pass (with the existing `test_hot_path_bench.py`); black, ruff and `mypy --strict` are clean on the five
tools. No test starts a daemon. **The provisioning gap is handled in the tools**: they run on whatever interpreter
runs them, take the tree through `--src`/`PYTHONPATH`, and find the relay (`--relay`, then
`HOOKS_DAEMON_RELAY_BINARY`, then `<main checkout>/untracked/bin/hooks-relay`) and the live daemon's pid file through
`git rev-parse --git-common-dir`, so a plan worktree with no venv or relay of its own works.

**The `evidence/phase1/` copies are kept unchanged**, as the record of what produced the round-2 numbers (the
running sampler uses that copy). `CLAUDE/Performance/BASELINE.md` points at the tools for reruns.

### Baselines and budgets (`CLAUDE/Performance/daemon-budget.json`, documented in README "Daemon budget")

| Number            | Baseline (round 2, quiet host)                                                                                   | Budget                                     | Headroom                                |
| ----------------- | ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------ | --------------------------------------- |
| Idle memory       | 110,792 KiB VmRSS                                                                                                | 131,072 KiB                                | +18%, about one release's module growth |
| Per-call memory   | 0 KiB peak over pre-call; 0 KiB growth over 900 calls                                                            | 1,024 KiB per call; 2,048 KiB per run      | absolute: zero measured                 |
| Per-call latency  | wall p50 4.9 / 9.3 / 12.0 / 119.0 / 4.8 ms; CPU 5.0 / 9.2 / 12.1 / 118.9 / 4.5 ms (Read/Edit/Bash/Write16k/deny) | 1.5x, rounded up, wall and CPU per payload | round-to-round and load spread          |
| Disk I/O per call | 0 B read; 205 to 614 B written (mean)                                                                            | 4,096 B read; 2,048 B written              | one page; about 3x the highest mean     |

The reasons are in the README, row by row. The budget is not gated (a run needs a daemon and a quiet host); `check`
exits 1 on any violation, so it can be gated later without changing the tool.

## Commits

- `6787d6076` Task 1.7: tools, tests, `daemon-budget.json`, README and BASELINE sections.
- The commit carrying this report, its JSON and `evidence/phase1/spawn_trace.py`, `spawn_summary.py`.

## Still missing

- What triggers the per-prompt scratch `git grep` (finding 1), and its cost on `/workspace`'s real scratch tree.
- The Stop's fixed wait (finding 4).
- Child cost of the handlers the payloads did not trigger: teamchat seat probes (needs a seat), `gh` calls,
  eslint (not installed), `git-hooks-executable-fixer`, the status line.
- Frequencies for handlers that spawn in `matches()` and decline (no verdict row): only proxies given.
- The budget has not been checked against a fresh run of the promoted `percall_bench.py`; its baseline is round 2's
  run of the evidence copy, whose logic it keeps (children CPU is the one new column).

## Rerun

From the worktree root, `PY=/workspace/untracked/venv-workspace-py313-ee75a947/bin/python`, `M` the committed
snapshot (with an `origin` remote), `E=CLAUDE/Plan/00658-plugin-system-design/evidence/phase1`:

```bash
PYTHONPATH=$M/src $PY $E/spawn_trace.py trace  $M out/trace.json  --sends 3
PYTHONPATH=$M/src $PY $E/spawn_trace.py daemon $M out/daemon.json --sends 4 --runtime-dir /tmp/hooks-daemon-0/p658t14
$PY $E/spawn_summary.py out/trace.json out/daemon.json
PYTHONPATH=$M/src $PY scripts/perf/hot_path_bench.py run --project $M --payloads <dir with a git-commit payload> --rounds 5
```

The four Task 1.7 tools: see `CLAUDE/Performance/README.md`, "Reproduce".
