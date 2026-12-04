# Task 7.1: the spawn cutoff near the usage limit

Branch `plan-00479-t71-spawn-cutoff`. Commits: `2e8156eeb` (config and pure decision), `ff35be5f4` (handler,
status line, docs), and the commit carrying this report (CLAUDE.md enforced-handlers line, PLAN tick).

## What was built

- **Config** (`config/models.py`): top-level `usage_spawn_cutoff` (`UsageSpawnCutoffConfig`: `enabled` true,
  `five_hour`/`seven_day` default 95, `threshold_percent` for both, each 1 to 99, strict). `HostConfig` gains
  an optional `usage_spawn_cutoff` block that replaces the top-level block for matching hosts; the first
  matching entry in config order that carries a block wins (`resolve_spawn_cutoff_config`).
- **Pure decision** (`core/usage_spawn_cutoff.py`): `spawn_kind` (Agent/Task, Workflow, Bash with a literal
  `run_in_background: true`) and `spawn_cutoff_due` (live and fresh windows only; highest percentage wins,
  a tie goes to `five_hour`; a window whose host ceiling is at or below its threshold is skipped).
- **World reader** (`utils/usage_spawn_cutoff.py`, `active_spawn_cutoff`): reuses `PauseEnvironment`,
  `session_ceiling` and the early-tick freshness limit `EARLY_READING_MAX_AGE_SECONDS` (15 minutes). Stands
  down for an empty session id, synthetic traffic, no project context, or the owner's override
  (`read_usage_override`, so an unreadable marker also clears it, matching the pause). Any exception is
  logged via `log_and_continue` and allows.
- **Handler** (`handlers/pre_tool_use/usage_spawn_cutoff.py`): priority 10 (right after the pause tool gate
  at 9), terminal, `HandlerScope.MAIN`, tags BLOCKING + WORKFLOW (not SAFETY: the spec says fail open; the
  reason is recorded in `test_pretooluse_fail_closed_tagging.py`). Plain deny, no halt. The reason names the
  window, its floored percent, the threshold and the wind-up steps, followed by the `R-USAGE-SPAWN-CUTOFF`
  rule text. `handle` re-reads the cutoff, so an override given between `matches` and `handle` allows.
- **Status line** (`usage_indicator.py`): `🧵 no spawns 7d 96%`, placed before any `⏳ compact` marker,
  hidden beside a live pause; explained in `explain_segment` (`status-line-explained`).
- **Registration**: HandlerID, Priority, RuleID, init template, both yaml configs, HANDLER_REFERENCE,
  guidance-coverage verdict, evasion classification, the repo CLAUDE.md enforced-handlers line.
- **Docs**: CONFIGURATION.md section "Below the pause: the spawn cutoff", CcySupervisor.md bullet (the
  supervisor does nothing for it), release note 169, two `config-changes` entries (`usage_spawn_cutoff`
  and `handlers.pre_tool_use.usage_spawn_cutoff`).

## Decisions worth a second look

- **Ceiling stand-down is narrower than Task 9.4's.** The cutoff stands down only where the ceiling is at
  or below the threshold. It does not also stand down once usage passes a ceiling above the threshold (9.4
  does). The pause tool gate runs first at priority 9 and already refuses every spawn there. If the pause
  cannot start (its record write fails, so it fails open), the cutoff still refuses spawns instead of
  letting them through.
- **Sub-agents are exempt**, including a background Bash started by a running sub-agent ("running
  sub-agents are never touched", as the pause treats them).
- **No once-per-crossing notice.** The proposal's "told once when the threshold is first crossed" is not
  built: the owner's decision did not list it, and every deny carries the wind-up instruction.

## Verification

- New tests: `tests/unit/core/test_usage_spawn_cutoff.py`, `tests/unit/utils/test_usage_spawn_cutoff.py`,
  `tests/unit/handlers/pre_tool_use/test_usage_spawn_cutoff.py`, and `TestSpawnCutoffMarker` in
  `tests/unit/handlers/status_line/test_usage_indicator.py`. All pass.
- Registry and integration checks: example config, guidance coverage (including the CLAUDE.md section
  check), fail-closed tagging, blocking-handler evasion, handler reference, rule parity, constants,
  `tests/unit/daemon/`, `tests/unit/handlers/status_line/`. All pass.
- Targeted QA: format, lint, type_check, error_hiding, magic_values, handler_reference,
  inline_suppressions, docs_qa, plan_qa. All pass. The full suite was not run (coordinator gate).

## Not done

- `.claude/HOOKS-DAEMON.md` was not updated by hand. It is generated, so the next daemon restart writes
  the new row.
- No live probe. The deny needs a real reading at 95% or above, which a probe cannot create. The
  acceptance test is declared `harness_cannot_produce`.

## CI fixes (PR #393)

### Tool-call guards and session modes

`tests/unit/handlers/test_session_mode_readers.py` failed: both `usage_spawn_cutoff` and
`long_running_command_guard` were reported as mode readers. The rule there (Plan 00501) is that a
session mode turns off work-driving machinery and never a guard, so a guard must decide the same in
every mode. The only PreToolUse exception is `usage_pause_tool_gate`, because it IS the usage-paused
mode's own gate, and it reads the pause record only.

Neither guard reads a mode. The scan flagged them only because they imported `PauseEnvironment` (a
clock, a config loader and a usage-snapshot loader) from `utils.usage_pause_gate`, which also holds the
pause record logic. The shared `utils.usage_spawn_cutoff` reads the usage reading, the config and the
owner's override marker (`.usage-override`). It never reads the pause record (`.usage-paused`) or the
session-modes registry, and the override is not a `SessionMode`. So adding the two guards to the
exception list would have been wrong: a general guard such as `long_running_command_guard` is exactly
what the rule exists to keep out.

The fix keeps the guards off the inventory by moving the neutral seam out of the pause module:

- New `utils/usage_environment.py` holds `UsageEnvironment` (renamed from `PauseEnvironment`),
  `load_project_config` and `default_usage_loader`. `utils.usage_pause_gate` imports them. Every caller
  was updated, with no alias left behind.
- The two guards, `utils.usage_spawn_cutoff`, the pause gates, the CLI, `usage_indicator` and
  `context_sidecar` now import the seam from the new module. `context_sidecar` still imports
  `session_ceiling` from the pause module, so its existing inventory entry stays.
- New test `test_the_shared_spawn_cutoff_reads_no_mode_state`. The handler scan cannot see
  `utils/usage_spawn_cutoff.py`, so this test checks that it references no registry or pause-record
  accessor. A future change that makes the cutoff depend on a mode will fail there.

### Other failures

- `tests/integration/test_handler_scope_defaults.py`: `usage-spawn-cutoff` was added to `_EXPECTED_MAIN`.
- `.claude/HOOKS-DAEMON.md` was regenerated with this checkout's generator. The command is the same one
  the drift checker runs: `python -m claude_code_hooks_daemon.daemon.cli generate-docs` with the
  worktree `src` on `PYTHONPATH`.
- I checked the other tests that keep handler lists (`test_guards_identical_in_every_mode`,
  `test_default_enabled_template_consistency`, `test_pretooluse_fail_closed_tagging`,
  `test_wrapper_name_client_mode`). None of them needed the new handler added, and they pass.

## Default raised to 97% (owner ruling, relayed by the coordinator)

The owner ruled that the cutoff is on for everyone at 97% by default, and that projects can override it.
`USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT` is now 97. Every statement of the old 95% default was updated: the
model docstrings, handler and status-line text, `init_config`, both yaml configs, `CONFIGURATION.md`,
`HANDLER_REFERENCE.md`, `CcySupervisor.md`, the v3.77.0 config-changes entry and release note 169. The
`🧵 no spawns` examples now show 98%, because 96% no longer trips the cutoff. Tests that used readings
of 95 to 96.9 to trip the cutoff now use readings at or above 97.

Per-window override: a project already sets `usage_spawn_cutoff.five_hour` and `seven_day` (or
`threshold_percent` for both) at the top level, or in a `hosts:` entry. Two tests now go through
`Config.model_validate`, as a project's yaml does:
`test_a_project_config_overrides_each_window` (core) and
`test_a_project_threshold_below_the_default_applies` (utils).
