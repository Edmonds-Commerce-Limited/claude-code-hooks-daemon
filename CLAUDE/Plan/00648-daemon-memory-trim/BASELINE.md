# Plan 00648 Task 1.1: daemon memory baseline

Measured on main `9d738b4d0`, Python 3.13.5, aarch64 Linux, by `scripts/measure_daemon_memory.py`. All figures are kB or MiB as labelled. Nothing here touched the `/workspace` daemon.

## Headline

| Daemon                                                                                  | VmRSS                       | VmHWM                       | RssAnon | Pss                         | Uss       | Threads |
| --------------------------------------------------------------------------------------- | --------------------------- | --------------------------- | ------- | --------------------------- | --------- | ------- |
| `/workspace` daemon, 38 s after restart (taken earlier, by hand)                        | 211,724                     | 349,960                     | 199,816 | not taken                   | not taken | 3       |
| Throwaway root: this repo's config and plugins, no project content (5 s / 30 s / 120 s) | 100,244 / 100,308 / 100,308 | 100,244 / 100,308 / 100,308 | 89,436  | 91,229 / 91,188 / 90,977    | 89,436    | 2       |
| Throwaway root: local clone of this repo's HEAD (5 s / 30 s / 120 s)                    | 114,448 / 114,448 / 111,824 | 114,448 / 114,448 / 113,528 | 103,832 | 104,977 / 105,395 / 104,622 | 103,832   | 2       |

Finding 1: a fresh daemon costs about 100 MiB (Pss 91 MB) for the handler set alone, and it is flat from 5 s to 120 s. Start-up is not slow to settle; the 5 s figure is the settled figure.

Finding 2: the 211 MB RSS and 350 MB high-water mark of the `/workspace` daemon are about 100 MB and 235 MB above anything a daemon of the same code reaches on a clean clone. The excess follows the project's size, not the handler count. The one cause measured (below) is the whole-repository git scan: `/workspace` has 217,507 untracked-and-ignored paths (virtualenvs, worktrees, scratch). That scan alone costs this much in a fresh process:

| Repository    | Scan time | RSS before | RSS after | VmHWM   | Paths held                                               |
| ------------- | --------- | ---------- | --------- | ------- | -------------------------------------------------------- |
| `/workspace`  | 2.28 s    | 38,260     | 104,584   | 131,248 | 8,709 tracked, 217,507 ignored-untracked, 226,219 in all |
| clone of HEAD | 0.17 s    | 38,292     | 40,984    | 40,984  | 8,709 tracked, 21 ignored-untracked                      |

So one scan retains about 66 MB and peaks about 93 MB above its start in `/workspace`. The daemon runs this scan for the SessionStart secret-file sweep, and a narrowed form of it for the protected-file index, so a transient peak well above the settled RSS follows.

I could not reproduce 350 MB exactly, because that needs the live `/workspace` state and a second daemon on it is not safe to start. What is established: the start-up code of a clean tree peaks at 100-114 MB, the scan adds 66 MB retained and 93 MB at peak on this repo, and the remaining gap (about 30 MB RSS, 140 MB HWM) is not yet attributed. Task 1.2 (a replayed session on this repo) should close it.

## Where the clean-tree 100 MB goes (in-process, no tracemalloc, `peak` mode)

| Stage                                                               | VmRSS   | Step                                                                  |
| ------------------------------------------------------------------- | ------- | --------------------------------------------------------------------- |
| Interpreter, `daemon.cli` and `config.models` imported              | 54,004  | baseline                                                              |
| `Config.find_and_load`                                              | 92,500  | +38,496 (imports the config models, validates, loads the handler set) |
| `_build_initialised_controller` (discovery, registration, plugins)  | 95,104  | +2,604                                                                |
| deferred: guard-index pre-warm                                      | 95,176  | +72                                                                   |
| deferred: CLAUDE.md guidance injection                              | 102,828 | +7,652 (retained after it finishes)                                   |
| deferred: agent-asset sync, directory-role-rules sync, relay repair | 102,844 | +16                                                                   |

The same run on the clone: 54,012, 92,496, 95,104, 95,188, then 100,912 after CLAUDE.md injection (+5,724), ending 101,092. VmHWM equals VmRSS at every stage in both, so a clean tree has no start-up spike: the peak is the settled value.

tracemalloc inflates RSS a great deal (it took the config-load stage to 259 MB), so every RSS figure in this file is from a run with it off, and tracemalloc is used only for relative allocation sites.

## Handler cost (`handlers` mode)

RSS after importing `daemon.cli` and `daemon.server`: 53,928. RSS after importing every handler module (228 modules, what `HandlerRegistry.discover()` does): 83,496. So handler discovery costs about 29.6 MB RSS, of which tracemalloc sees 8.66 MB as Python objects; the rest is code objects, module dicts and allocator overhead.

Top handler modules by tracemalloc bytes at import (top 25 of 228):

| KiB  | Module                                       | KiB | Module                                   |
| ---- | -------------------------------------------- | --- | ---------------------------------------- |
| 1218 | pre_tool_use.scratch_cap_guard               | 195 | pre_tool_use.reference_repo_freshness    |
| 876  | pre_tool_use.subagent_full_qa_blocker        | 180 | pre_tool_use.write_protected_paths       |
| 391  | stop.goal_loop_detector                      | 171 | post_tool_use.background_process_tracker |
| 298  | post_tool_use.goal_injection                 | 150 | pre_tool_use.host_seat_lane_guard        |
| 282  | pre_tool_use.secret_file_guard               | 133 | pre_tool_use.project_containment         |
| 273  | pre_tool_use.plan_journal_guard              | 127 | pre_tool_use.lsp_enforcement             |
| 250  | post_tool_use.plan_fact_check_feed           | 113 | pre_tool_use.workflow_fanout_advisor     |
| 234  | worktree_create.worktree_create_handler      | 104 | pre_tool_use.guard_config_commit_gate    |
| 230  | pre_tool_use.human_approval_check            | 96  | pre_tool_use.agent_dispatch_recorder     |
| 215  | user_prompt_submit.idle_housekeeping_advisor | 90  | post_tool_use.recovery_cron_advisor      |
| 215  | pre_tool_use.pipe_blocker                    | 90  | post_tool_use.command_hints              |
| 204  | pre_tool_use.sensitive_content               | 80  | pre_tool_use.pip_break_system            |
|      |                                              | 78  | session_start.deployed_artefact_drift    |

The first import of a shared helper is charged to whichever handler imports it first, so the top two rows (and `stop.goal_loop_detector`) include helpers other handlers reuse. The distribution is flat: no handler is individually worth cutting. The cost is the 228 modules together, around 38 KiB each on average in Python objects.

Third-party modules: no handler module pulls in a third-party package that the core had not already loaded (`new_third_party` is empty for all 228). The core import loads `pydantic`, `pydantic_core`, `annotated_types`, `typing_extensions`, `typing_inspection`, `yaml`, `psutil` and `mdformat`. The heavy ones by import time are `pydantic` 53 ms and `pydantic_core` 42 ms cumulative, then `yaml` 23 ms and `psutil` 13 ms. `asyncio` is 46 ms.

## Import time (`importtime` mode)

`python -X importtime` over `daemon.cli`, `daemon.server`, then `HandlerRegistry().discover()`. The 20 heaviest cumulative imports, ms:

| ms  | Import                   | ms  | Import                                 |
| --- | ------------------------ | --- | -------------------------------------- |
| 815 | daemon.cli               | 80  | handlers.post_tool_use.merge_qa_report |
| 598 | daemon (package)         | 78  | core.branch_inventory                  |
| 349 | claude_code_hooks_daemon | 65  | handlers.status_line.thread_registry   |
| 338 | core.front_controller    | 65  | handlers.status_line                   |
| 338 | core                     | 52  | handlers.session_start                 |
| 229 | core.acceptance_test     | 139 | config.models (package)                |
| 189 | core.hook_result         | 112 | config.models                          |
| 175 | handlers.post_tool_use   | 108 | daemon.server                          |
| 140 | daemon.config            | 131 | handlers.pre_tool_use                  |
| 90  | daemon.work_queue_cli    |     |                                        |

(Nested rows overlap: a parent's cumulative figure contains its children's.) The start path imports `daemon.cli`, a very large module, and with it `work_queue_cli`, `acceptance_test`, `branch_inventory` and the other command modules that a running daemon never calls.

## Start-peak cause

On a clean tree there is no peak above the settled RSS (see the stage table). A traced run of the whole start-up path on the clone saw a 48.8 MB traced peak with these top sites at the peak:

| KiB           | Site                                                                                 |
| ------------- | ------------------------------------------------------------------------------------ |
| 12,354        | `<frozen abc>:123` (class creation: ABC handler classes and pydantic models)         |
| 12,161        | `<frozen importlib._bootstrap_external>:784` (code objects of every imported module) |
| 3,757 / 2,218 | `pathlib/_local.py:274`, `:240` (Path objects)                                       |
| 2,973 / 1,024 | `utils/git_file_states.py:241` and `:118` (the path sets of the git scan)            |
| 1,713         | `dataclasses.py:498`                                                                 |

The git scan is already visible in the traced peak on a tree with 21 ignored paths. On `/workspace`, with 217,507 ignored paths, the same two lines are a measured contributor to the high-water mark above RSS (about 140 MB of the live HWM is still unattributed; see the Headline) (the scan's stdout string, its list of lines and the resulting frozenset exist at the same time, and the sets stay).

## Ranked trim candidates for Phase 2

Estimates are from the measurements above and are to be re-measured with this same script after each cut.

| Rank | Candidate                                                                                                                                                                                                                                                                                              | Estimated saving                                                                    | Basis                                                                                                  |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| 1    | The whole-repository git scan (`utils/git_file_states.py`): do not hold ignored-untracked paths the callers never read, and stream `git ls-files` instead of reading it whole into a string, then a list, then a frozenset. Narrow the SessionStart sweep's scan the way the index build's already is. | about 66 MB retained and about 93 MB at peak on `/workspace`; none on a clean clone | `gitscan` mode, `/workspace` vs clone                                                                  |
| 2    | Load only the handler modules that are enabled and event-relevant, instead of importing all 228 at discovery.                                                                                                                                                                                          | 10-20 MB of the 29.6 MB                                                             | `handlers` mode; the saving depends on how many are disabled in a given project, so measure per config |
| 3    | Keep command-only code out of the daemon's import path: `daemon.cli` (815 ms, a 16,000-line module) pulls in `work_queue_cli`, `acceptance_test`, `branch_inventory` and others; import them in the command that uses them. Also lazy-import `mdformat` and `psutil`.                                  | 5-15 MB and about 0.3-0.5 s of start time                                           | importtime table; the RSS split is not yet measured per module                                         |
| 4    | Release the CLAUDE.md injection's working set after it finishes (it retains 5.7-7.7 MB).                                                                                                                                                                                                               | 5-8 MB                                                                              | `peak` mode deferred stage                                                                             |
| 5    | Trim the 100 MB floor shared by every handler: a `gc.freeze()`-style or `__slots__` pass over the ABC handler classes and pydantic models (the two largest traced sites, about 12 MB each).                                                                                                            | uncertain, 0-10 MB; only worth it after 1-4                                         | traced peak table                                                                                      |

Candidates 2 and 3 overlap (both remove modules from the start path); count the saving once when both land.

## Reproduce

Run from the checkout root; `PY` is the project venv's python.

```bash
PY=/workspace/untracked/venv-workspace-py313-ee75a947/bin/python
export PYTHONPATH=$PWD/src:$PWD
D=untracked/scratch   # captures go here, inside the checkout

# 1. a separate daemon (minimal root, then a clone of HEAD), sampled at 5/30/120 s, then stopped
$PY scripts/measure_daemon_memory.py daemon --checkout $PWD --root $PWD/$D/m1 > $D/daemon.json
$PY scripts/measure_daemon_memory.py daemon --full-clone --checkout $PWD --root $PWD/$D/m2 > $D/daemon_full.json

# 2. import time, top 20 (use --top 5000 for every import)
$PY scripts/measure_daemon_memory.py importtime > $D/importtime.json

# 3. handler cost: RSS before/after discovery, per-module tracemalloc, third-party modules
$PY scripts/measure_daemon_memory.py handlers > $D/handlers.json

# 4. stage RSS and VmHWM (no tracemalloc), then the allocation sites at the traced peak
$PY scripts/measure_daemon_memory.py peak --root $PWD/$D/m1 > $D/peak.json
$PY scripts/measure_daemon_memory.py peak --trace --root $PWD/$D/m2 > $D/peak_traced.json

# 5. what one whole-repository git scan costs for a repository (read-only)
$PY scripts/measure_daemon_memory.py gitscan --root /workspace > $D/gitscan.json
```

`daemon` runs for about two minutes. The `peak` roots must already exist, which the `daemon` runs create. The throwaway daemon gets its own socket and PID file from its own root's path, so it never meets the running daemon of the checkout.
