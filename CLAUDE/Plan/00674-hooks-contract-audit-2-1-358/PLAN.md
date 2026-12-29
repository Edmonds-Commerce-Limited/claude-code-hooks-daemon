# Plan 00674: hooks contract audit 2 1 358

**Status**: In Progress
**Created**: 2026-12-29
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration

## Overview

The `contract_staleness` advisory fired: the installed Claude Code (2.1.358)
is newer than the hooks contract's last audit (2.1.296). This plan is the
audit record. It re-reads the raw hooks page by
`docs/guides/HOOK-CONTRACT-REFRESH.md`, moves the vendored contract in
`contracts/claude-code-hooks/` to what the page says, and records what the
contract checkers then report.

Findings, every quote checked against the raw text, are in
[AUDIT.md](AUDIT.md): critical changes (section 1), drift (2), new (3),
removed (4), event count (5), common input fields (6) and checker results (7).

Daemon fixes are out of scope here. They go to the coordinator, who files
or plans them.

## Goals

- Every contract JSON value matches the 2.1.358 raw page verbatim (session
  UUIDs excepted, per the refresh guide).
- New events PreSkillShellCommand and Interrupt have contract files.
- META.json, both pinning tests and the vendored page move to the audited page.
- Each checker finding is recorded in AUDIT.md section 7.

## Non-Goals

- Handler, core, config, ALLOWLIST.yaml or INPUT-ALLOWLIST.yaml changes.

## Tasks

### Phase 1: Record

- [x] ✅ **Task 1.1**: Apply each DRIFT item and the CRITICAL caveats to the event files
- [x] ✅ **Task 1.2**: Add `PreSkillShellCommand.json` and `Interrupt.json`
- [x] ✅ **Task 1.3**: Move META.json and the two pinning tests to 2.1.358
- [x] ✅ **Task 1.4**: Re-capture the vendored hooks page with `remote-docs`
- [x] ✅ **Task 1.5**: Run `hook_contract` and `input_contract`; record results in AUDIT.md section 7

### Phase 2: Hand over

- [x] ✅ **Task 2.1**: Triage by the reviewing seat of the section 7 findings into fix tasks or allowlist entries (ruling in AUDIT.md section 7)
- [x] ✅ **Task 2.2**: Allowlist changes the triage assigns here (findings 3, 8, 9, 10), once the coordinator lifts the record-only limit
- [x] ✅ **Task 2.3**: Landed by .4 through the release line after findings 1, 2 and issue 1278

## Success Criteria

- [x] Pinning tests pass on the refreshed META.json
- [x] Vendored page `source_sha256` equals META.json `docs_sha256`
- [x] Section 7 findings triaged by the reviewing seat
- [ ] Triage allowlist changes made, with any allowlist change landing in the pending-release holding area like other unreleased work

## Delivery & Milestones

- Contract, META, tests and page committed on branch `docs/hooks-contract-audit`
