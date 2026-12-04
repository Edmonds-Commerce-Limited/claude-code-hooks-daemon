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
