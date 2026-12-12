# Plan 00650: code mode dogfood research

**Status**: Blocked
**Blocked by**: the owner. The two open tasks (1.5(a), 4.2) need a teammate seat with a permission mode that asks; only someone on the host can launch it. The non-Code-Mode seat (Tasks 5.1, 5.2) runs bypassPermissions. Asked as hooks-daemon questions-room Q11 (`$rTJqDd2rn4b2FFFZBtD8fR-5YtMGyx_pYFBdURZpwOw`).
**Created**: 2026-12-07
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Owner request: "start a new plan to research claude code "code mode" once
3.77.1 is done i want to move into it, you can start research/planning now with
a sub agent. The goal will be move this repo into "code mode" so we can
properly dog food it".

Code Mode is an experimental Claude Code feature (v2.1.323+) in which Claude
writes JavaScript, run by the `REPL` tool, that calls its tools. Hooks still
fire per inner call under the usual tool name, but the failure semantics,
the tool set (`Grep`/`Glob` come back on Linux) and the command text
(`cd 'dir' && cmd`) differ. Since 2.1.329 a PreToolUse hook that FAILS (non-zero
exit, crash, invalid JSON) lets a script's call through unless the hook sets
`"onFailure": "block"`. For a guard daemon that is a fail-open regression to
close before this repo runs in Code Mode.

The sourced facts live in [RESEARCH-code-mode.md](RESEARCH-code-mode.md). This
plan closes the guard gaps, measures what the docs leave open, then turns Code
Mode on for this repo's own sessions and proves the guards hold there.

## Goals

- Every blocking PreToolUse guard holds for calls made from Code Mode scripts,
  including when the forwarder crashes or times out.
- The undocumented behaviour (PostToolUse/PermissionRequest per inner call,
  transcript shape, `REPL` payloads) is measured and captured as contracts.
- This repo's own sessions run in Code Mode for dogfooding, with a documented
  way to turn it on and off.

## Non-Goals

- Turning Code Mode on for client projects by default (it is user-level opt-in;
  project settings cannot set it).
- Static analysis of the JavaScript in `tool_input.code` beyond what a named
  guard needs.
- Starting implementation before v3.77.1 ships (owner ordering).

## Tasks

### Phase 1: Research

- [x] ✅ **Task 1.1**: Collect the documented facts with sources into
  [RESEARCH-code-mode.md](RESEARCH-code-mode.md)
- [x] ✅ **Task 1.2**: Live measurement in a Code Mode session on the installed
  Claude Code: capture `REPL` PreToolUse and PostToolUse payloads, check whether
  PostToolUse and PermissionRequest fire per inner call, and record the
  transcript JSONL shape of a script with several calls. Done for everything
  this bypassPermissions session can show (RESEARCH 3.1); the three items it
  cannot show moved to Task 1.5
- [x] ✅ **Task 1.3**: Add the captured `REPL` shapes to
  `contracts/claude-code-hooks/` and a `REPL` constant to `ToolName`
- [x] ✅ **Task 1.4**: Vendor the Code Mode, env-vars, permissions and
  permission-modes pages into `remote-docs/` (PR #505)
- [ ] ⬜ **Task 1.5**: Measure what Task 1.2 could not: (a) PermissionRequest
  per inner call, in a session whose permission mode asks; (b) whether a timed
  out PreToolUse refuses the call in Code Mode (overlaps Task 4.2); (c) MEASURED:
  a `!` command bypasses tool hooks (JOURNAL/2026-12-09/085142Z-finding-de32c4.md). (a) and (b) remain

### Phase 2: Guard-gap fixes (TDD, before enabling)

- [x] ✅ **Task 2.1**: Decided (coordinator, engineering call): `onFailure: "block"` on both PreToolUse and PermissionRequest, because both are decision
  hooks and a guard daemon fails closed. Recovery when the forwarder itself
  cannot start: a human runs `! bin/hooks-daemon repair` in the prompt; Task 1.2
  confirmed (Task 1.5(c), JOURNAL/2026-12-09/085142Z-finding-de32c4.md) that a `!` command bypasses tool hooks in Code Mode, and the
  recovery line goes into the forwarder's failure message
- [x] ✅ **Task 2.2**: Emit the chosen `onFailure` from `canonical_hook_entry()`
  and reconcile existing installs through the settings merge and
  `validate_settings_hooks`. Emitted only when `claude --version` is known to be
  at least `MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE` (2.1.295); the
  `settings-merge` CLI probes it (PR #501); callout
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/001-decision-hooks-fail-closed.md`.
  The shipped template is now the version-blind
  `.claude/settings.template.json`; `.claude/settings.json` is this repo's live
  gated merge result, and the installer and bootstrap re-apply the gated merge
  after copying (PR #508)
- [x] ✅ **Task 2.3**: Extend Bash-only search guards to `Grep|Glob`
  (`root_recursion_guard`, `flaggable_content_channel_guard`; review
  `secret_file_guard` for `Glob`). Root recursion judges both tools by the
  root they walk; the flaggable guard judges `Grep` as `rg` and leaves `Glob`
  (names only) alone; `secret_file_guard` keeps `Glob` allowed (names, not
  content), now pinned by a test
- [x] ✅ **Task 2.4**: Tests for Bash guards with the `cd '<dir>' && <cmd>` prefix
  Code Mode produces (`destructive_git`, `bash_safe_mode`, `pipe_blocker`,
  `sed_blocker`, `project_containment`); the quoted `cd` operand is blanked by
  `blank_leading_cd_operand` before the scans (PR #504)
- [x] ✅ **Task 2.5**: Fix the handlers Task 1.2 found wrong in Code Mode: (a) the
  R-LONG-RUNNING-TIMEOUT remedy (PR #545), (b) `orchestrator_simulate` keeps
  counting a script's `write()`/`edit()` and says so in Code Mode terms, (c)
  `plan_journal_guard` allows a plain `mv` of a stamped entry between checkouts,
  (d) the transcript readers skip `isVirtual` inner-call entries
- [x] ✅ **Task 2.6**: Add a Code Mode line to `optimal_config_checker` beside the
  agent-teams check. Informational only: it never counts in the `cli check`
  score (PR #503)
- [x] ✅ **Task 2.7**: The Task 2.6 line reports "Code Mode: On" from the env var
  alone; a resumed non-Code-Mode session showed it while no `REPL` tool was
  offered (journal 2026-12-08 finding). Report the env var as "requested" and
  say only the session itself can confirm the tool is offered. Done: the line now
  reads "requested" / "not requested"

### Phase 3: Enable for this repo

- [x] ✅ **Task 3.1** (PR #507): Add `export CLAUDE_CODE_EXPERIMENTAL_CODE_MODE="${CLAUDE_CODE_EXPERIMENTAL_CODE_MODE:-1}"`
  to the tracked `.claude/ccy/ccy.env` (decided 2026-12-07; ccy layering from
  the fedora-desktop seat in the journal: that file reaches every ccy session of
  this repo and no other, a host value still overrides it, and it takes effect
  at the next launch). Not `~/.claude/settings.json`: in ccy that is this
  checkout's untracked `.claude/ccy/settings.json`, so it is neither reviewed
  nor shared
- [x] ✅ **Task 3.2** (PR #507): Add `REPL` to the `tools:` lists in `.claude/agents/*.md`
  (decided: the goal is to dogfood Code Mode, and an agent without `REPL` runs
  outside it), except read-only reviewers whose tool lists are deliberately
  narrow. Got it: `python-developer`, `qa-fixer`, `release-agent`,
  `transcript-inspector` (long multi-step Bash and search work). Kept narrow:
  `code-reviewer`, `security-reviewer`, `qa-runner`, `qa-full-runner` and the
  shipped `hooks-daemon-*` agents (read-only reviewers and fixed-command
  runners)
- [x] ✅ **Task 3.3** (PR #507): Document turning Code Mode on and off for this
  repo in `CLAUDE/SELF_INSTALL.md`, including that a Code Mode session cannot be
  resumed with Code Mode off

### Phase 4: Acceptance

- [x] ✅ **Task 4.1**: Run the acceptance-test playbook inside Code Mode, with
  the blocked calls made from scripts. A first probe set of ten guards passed
  on 2026-12-08 (RESEARCH 3.2). Full playbook: 170/177 sub-agent tests and
  17/21 main-thread tests pass in Code Mode; every failure is environmental
  or playbook drift, none Code-Mode-specific; see
  `subagent-reports/261208-acceptance-code-mode-opus.md`
- [ ] ⬜ **Task 4.2**: Fault injection: forwarder crash and Claude Code hook
  timeout must refuse a script's call. The nested-CLI route is dropped by the
  owner (`JOURNAL/2026-12-09/090015Z-decision-7eb019.md`); both cells are re-scoped to be measured by a teammate
  session in a throwaway project. Partial live evidence for the timeout cell:
  `JOURNAL/2026-12-08/221819Z-finding-d0cd80.md`; rig notes in
  [RESEARCH-fault-injection.md](RESEARCH-fault-injection.md)

### Phase 5: Both modes

Owner direction (`JOURNAL/2026-12-09/090015Z-decision-7eb019.md`): Code Mode and non-Code-Mode are both supported for
now, so acceptance runs in both.

- [x] ✅ **Task 5.1**: Non-Code-Mode teammate seat, for acceptance and for
  triaging non-Code-Mode reports. Its host env
  sets `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0`, because `.claude/ccy/ccy.env`
  defaults it on. The seat is `claude-code-hooks-daemon.4` (no `REPL`; Grep and
  Glob not offered; bypassPermissions, so it does not serve Task 1.5(a))
- [x] ✅ **Task 5.2**: The Task 5.1 seat runs the acceptance playbook in
  non-Code-Mode. 202 tests, 183 pass, no handler failure. The rest are terse
  repeat-reason pattern misses, missing lint tools, Grep/Glob not offered, and
  playbook drift; see `subagent-reports/261211-acceptance-non-code-mode-opus.md`
- [x] ✅ **Task 5.3**: The bug reporters record Code Mode: `bug-report` and
  `issue-report` carry a "Code Mode" line: requested from the env var (shared
  `utils/code_mode.py`), and when this project's daemon last saw a `REPL`
  PreToolUse, with a session id prefix. The daemon keeps that sighting in one
  overwritten file, written off the hot path and skipped for the same session
  within a minute (`daemon/repl_sighting.py`); callout
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/144-bug-reporter-records-code-mode.md`

## Success Criteria

- [ ] A forwarder crash or timeout refuses a Code Mode script's tool call
  (fault-injection test passes).
- [x] Every blocking guard that covers searches covers `Grep` and `Glob` too
  (Task 2.3).
- [x] Acceptance tests pass in a Code Mode session of this repo.
- [x] Acceptance tests pass in a non-Code-Mode teammate session (Tasks 5.1, 5.2).
- [x] `bug-report` and `issue-report` bodies state whether Code Mode was
  requested and when the daemon last saw a REPL tool call (Task 5.3).
- [x] `REPL` hook payload contracts are committed
  (`contracts/claude-code-hooks/PreToolUse.json`, `PostToolUse.json`, `PostToolBatch.json`).
- [x] The release consequences are written in the pending-release holding area
  `CLAUDE/UPGRADES/UNRELEASED/` and cited here (Task 4.3: the release-notes
  callout; no config key changed, so no config-changes manifest).

## Delivery & Milestones

- Research document: [RESEARCH-code-mode.md](RESEARCH-code-mode.md)
