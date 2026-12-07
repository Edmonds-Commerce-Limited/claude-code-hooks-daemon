# Code review: Plan 00479 Task 7.1, the spawn cutoff (PR 393)

Scope: commits `2e8156eeb`, `ff35be5f4`, `06a36ce0f` on `plan-00479-t71-spawn-cutoff`. Spec: "The owner's
decision" in [SINGLE-THREAD-CUTOFF.md](../SINGLE-THREAD-CUTOFF.md). Read-only review. The four new or changed
test files (218 tests) pass with the workspace venv.

**Verdict: APPROVE.** No blocking findings. There are 2 important findings and 6 suggestions, all
non-blocking. Each one below includes a file:line and a fix, so it can be filed as a plan task.

## What was checked and holds

- **Spawn kinds.** `Agent` and `Task` come through `SUBAGENT_DISPATCH_TOOL_NAMES`, along with `Workflow` and
  `Bash` with `run_in_background is True` (`core/usage_spawn_cutoff.py:63-78`). A string `"true"` is not
  counted. That matches the rest of the codebase (`background_process_tracker.py:386`), and Claude Code
  validates the boolean against the tool schema before PreToolUse runs, so this is not a gap.
- **Things it does not deny.** Foreground Bash, `run_in_background: false`, other tools, and stale, expired
  or absent windows are all tested in the core, utils and handler tests. A stale window does not hide a fresh
  one (`test_a_stale_window_does_not_hide_a_fresh_one`). Sub-agents are exempt through `HandlerScope.MAIN`.
- **Override.** It uses the same `read_usage_override` the pause uses. That covers session scoping, expiry,
  an unreadable marker (counts as an override) and a malformed marker (ignored), and all four have tests.
  `handle` re-reads the override, so an override given between `matches` and `handle` allows the call. A
  terminal ALLOW does not end the PreToolUse chain (`core/chain.py:8-16`), so that re-read cannot hide later
  handlers.
- **Ceiling stand-down.** The pause tool gate (priority 9) also enters the pause on PreToolUse
  (`usage_pause_tool_gate.py:131`). So when the ceiling is at or below the threshold, the pause already
  holds the window before the cutoff would fire, and no window is left unguarded mid-turn.
- **Fail-open.** This repo runs `strict_mode: true` (`.claude/hooks-daemon.yaml:8`), where a handler
  exception becomes a deny. Every read of the world happens inside `active_spawn_cutoff`'s broad catch
  (`utils/usage_spawn_cutoff.py:46-62`). The only code outside it is `spawn_kind` (a membership test on
  `tool_name`, which cannot raise on a real string payload) and building the reason text after the deny is
  already decided. No path denies a call that should have been allowed.
- **Per-host resolution** follows the documented rule: the first matching entry that has a block wins, and
  it is tested.

## Important

### I1. Conflicting instructions with `long_running_command_guard`, and the way out is an untracked `&` (confidence 80)

**Location:** `handlers/pre_tool_use/usage_spawn_cutoff.py:62-66` (the reason says "Foreground Bash and every
other tool still work") against `handlers/pre_tool_use/long_running_command_guard.py:369` ("Re-issue the
same Bash call with run_in_background set") and `:21-22` (it never judges a command ending in a lone `&`).
The guard is enabled in deny mode in this repo (`.claude/hooks-daemon.yaml:840-845`).

**Problem:** At the cutoff, the wind-up step "commit and push" usually needs QA first. A foreground
`pytest`, or a `timeout 600 ...`, is denied by the long-running guard, which says to run it in the
background. The background retry is denied by the cutoff, which says foreground Bash still works. Two
handlers each send the agent to the other. A careless agent has two ways out:

- `MUST_RUN_FOREGROUND_BECAUSE=`. Only the long-running deny names this, and the cutoff deny does not.
- A trailing `cmd &`. Neither handler judges it, so the agent ends up with a detached job the harness does
  not track, which is the very kind of spawn the cutoff exists to stop.

**Fix:** Pick one of these:

- (a) `long_running_command_guard` stands down, or rewrites its fix text to the foreground hatch, while
  `active_spawn_cutoff(hook_input, env)` is not None.
- (b) The cutoff's background-Bash deny names the hatch, for example: "a long command: run it in the
  foreground with `MUST_RUN_FOREGROUND_BECAUSE=\"usage spawn cutoff\"; <command>`".

Pin the fix with a chain-level test: a fresh 96% snapshot, then foreground `pytest`, then a
`run_in_background` retry. The test asserts the agent is given a path that one of the two handlers
accepts.

**Reproduction:** Reading the two deny texts above shows it. No probe is possible, because the cutoff needs
a live reading of 95% or more (the same limit the developer noted).

### I2. Two off switches, and the status-line marker follows only one (confidence 75)

**Location:** `handlers/status_line/usage_indicator.py:278-296` (`_spawn_cutoff_chip`; its docstring at
`:283-285` says "so the marker and the deny agree"). The switches are `config/models.py`
`UsageSpawnCutoffConfig.enabled` and `handlers.pre_tool_use.usage_spawn_cutoff.enabled`.

**Problem:** The cutoff can be turned off two ways: the block's `enabled` (top level or per host) and the
handler's own `enabled`. The marker calls `active_spawn_cutoff`, which reads only the block. An operator who
turns it off the usual daemon way (`handlers.pre_tool_use.usage_spawn_cutoff.enabled: false`) sees
`🧵 no spawns 7d 96%` while nothing is denied. That marker is wrong, and it is the one surface the owner
reads. The config-changes `migration_note` names only the block switch, so the docs do not mention this
either.

**Fix:** Make the marker honour the handler's enablement too, by reading
`config.handlers.pre_tool_use.usage_spawn_cutoff` the way other status segments read handler state. Add a
test: handler disabled, block enabled, 99% gives no marker. Alternatively, document that the block switch is
the only supported off switch, and have the handler's `enabled: false` warn.

## Suggestions (non-blocking, file each one)

- **S1. Freshness is tied to the resume-tick constant.** `utils/usage_spawn_cutoff.py:77` uses
  `EARLY_READING_MAX_AGE_SECONDS`. That value is derived from the 10-minute resume-cron interval
  (`usage_pause_gate.py:99-104`), so retuning the tick would silently change the cutoff. Fix: add a
  dedicated `SPAWN_CUTOFF_MAX_READING_AGE_SECONDS` that may alias the same value, with its own rationale.
- **S2. Redundant check.** `core/usage_spawn_cutoff.py:139` tests `window is None` and then calls `_counts`,
  which tests it again (`:96`). Fix: drop the outer check, or make `_counts` take a non-optional
  `UsageWindow`.
- **S3. Misleading template placement.** `daemon/init_config.py:224-225` lists `usage_spawn_cutoff` under
  `# SAFETY HANDLERS (Priority 10-20)`, but it is deliberately not SAFETY (it fails open). Fix: move the
  line up beside `usage_pause_tool_gate`, or add its own comment line.
- **S4. Sub-agent exemption is only tested by an attribute.** The handler tests assert
  `scope == HandlerScope.MAIN` (`tests/unit/handlers/pre_tool_use/test_usage_spawn_cutoff.py`, `TestInit`).
  Nothing sends an `agent_id` payload through the scope filter, yet "running sub-agents are never touched"
  is half the owner's rule. Fix: add one dispatch-level test where a sub-agent's background Bash at 99% is
  allowed.
- **S5. "On by default for every host" overstates it.** In practice the cutoff needs the daemon status line
  to feed the snapshot. Without it there is never a fresh reading, so the cutoff is inert. Fix: add one
  sentence to `docs/guides/CONFIGURATION.md` ("Below the pause") and release note 169.
- **S6. Per-host semantics differ from `usage_ceiling`.** The ceiling takes the lowest value across all
  matching entries (`utils/host_usage_ceiling.py:50-60`). The cutoff takes the first matching block, whole
  (`core/usage_spawn_cutoff.py:81-91`). Both are defensible, and the cutoff's rule is documented and
  tested. The spec said "per host like `usage_ceiling`", so record the choice in SINGLE-THREAD-CUTOFF.md, so
  nobody later "fixes" one to match the other.

## Developer's stated deviations

- **`.claude/HOOKS-DAEMON.md` not hand-edited:** correct. It is generated.
- **No live probe (`harness_cannot_produce`):** acceptable. The deny needs a real reading of 95% or more.
  Unit coverage of the decision is thorough. S4 is the gap worth closing in its place.
- **Ceiling stand-down narrower than Task 9.4:** sound. Above the ceiling the pause tool gate (priority 9)
  refuses everything first. If the pause cannot start, the cutoff still refuses spawns, which is the safer
  of the two failures.
- **No once-per-crossing notice:** acceptable. The owner's decision does not list it, and every deny
  carries the wind-up steps. But it is a departure from the proposal as filed (item 2), recorded only in
  the sub-agent report. Note it in SINGLE-THREAD-CUTOFF.md as a descoped item.

## Not findings

- A `SendMessage` that resumes a stopped sub-agent is new parallel work in practice, but the spec names
  only Agent/Task, Workflow and background Bash. `resume_guard` already covers cold resumes.
- A `cmd &` or `nohup` spawn is outside the spec's literal `run_in_background`. It matters here only through
  I1.
