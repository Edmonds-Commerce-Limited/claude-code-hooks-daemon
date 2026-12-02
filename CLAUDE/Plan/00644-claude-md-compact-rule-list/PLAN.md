# Plan 00644: claude md compact rule list

**Status**: In Progress
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

A client reported the injected `<hooksdaemon>` block as 73% of its CLAUDE.md. On this repository the block was 149,523 bytes. Most of it was the "All other enforced rules" table: one four-column row per enforced rule, padded by the markdown formatter to the widest cell, about 102k characters for 136 rows. Plan 00116 promised a table of a few KB and nothing measured the block afterwards, so the size grew with the rule count.

The same table had a correctness defect: `RuleFormatter.table_row` did not escape `|`, and in GFM a pipe splits the cell even inside a code span, so R-CURL-PIPE-SHELL and other rules lost their Fix cell.

## Goals

- Every table cell escapes `|`, and every generated row parses to exactly four cells.
- The progressive tier is rendered by default as one `ID: blocked -> fix` line per rule (`claude_md.rules_format: list`); `table` restores the table.
- A size gate: `claude_md.max_block_chars` (default 45,000) adds a SessionStart advisory, and an integration test fails when the default block outgrows it.

## Non-Goals

- Changing promoted handlers' prose or the advisories list.
- Changing which rules are listed (every enforced rule still has a line).

## Tasks

### Phase 1: Implementation

- [x] ✅ **Task 1.1**: Escape pipes in `RuleFormatter.table_row`; add `RuleFormatter.list_line`.
- [x] ✅ **Task 1.2**: `claude_md.rules_format` and `claude_md.max_block_chars` config keys, wired through the controller to the injector.
- [x] ✅ **Task 1.3**: Size notice in `ClaudeMdInjector.current_notices()`.
- [x] ✅ **Task 1.4**: Tests over the real rule set (`tests/integration/test_claude_md_rule_rendering.py`).
- [x] ✅ **Task 1.5**: Configuration docs, config-changes entry, release note.
- [ ] ⬜ **Task 1.6**: Regenerate this repository's block after merge (daemon restart on main).

## Success Criteria

- [x] No generated table row has more or fewer than four cells.
- [x] The default block with every library handler enabled and nothing promoted is under 45,000 characters.
- [x] Release-bound consequences are in the holding area: `CLAUDE/UPGRADES/UNRELEASED/release-notes/135-claude-md-rules-as-a-compact-list.md` and the `claude_md.rules_format` / `claude_md.max_block_chars` entries in `CLAUDE/UPGRADES/UNRELEASED/config-changes/v3.77.0.yaml`.

## Delivery & Milestones

- Pull request from branch `claude-md-compact-rules`.
