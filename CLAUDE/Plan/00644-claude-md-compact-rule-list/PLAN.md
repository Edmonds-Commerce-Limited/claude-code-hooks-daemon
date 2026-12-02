# Plan 00644: claude md compact rule list

**Status**: In Progress
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

A client reported the injected `<hooksdaemon>` block as 73% of its CLAUDE.md. On this repository the block was 149,523 bytes, most of it the "All other enforced rules" table (one padded four-column row per enforced rule, about 102k characters for 136 rows). The same table had a correctness defect: `RuleFormatter.table_row` did not escape `|`, and in GFM a pipe splits the cell even inside a code span, so R-CURL-PIPE-SHELL and other rules lost their Fix cell.

The client's owner asked for the block to be DESIGNED (progressive disclosure, data-driven, token-measured) rather than patched, so this plan ships only the pipe fix. The size reduction waits for that design.

## Goals

- Every table cell escapes `|`, and every generated row parses to exactly four cells (pull request 319).
- Keep the measured "quick option" available, unmerged, as an input to the design (draft pull request 321).

## Non-Goals

- Choosing the block's design; a separate design document does that, and nothing of the quick option lands before the owner picks.

## Quick option (parked as draft PR 321, branch `claude-md-compact-rules-quick`)

- The progressive tier rendered as one `- ID: blocked -> fix` line per rule, by default (`claude_md.rules_format: list | table`).
- A `claude_md.max_block_chars` SessionStart advisory (default 45,000) and a test gate.
- Measured: this repository's CLAUDE.md fell from 149,523 to 73,919 bytes. With every library handler enabled and nothing promoted (157 rules, 48 advisories) the block is 55,467 characters as an unpadded table and 40,551 as a list (rules 33,167, advisories 5,386, intro 1,998). This repository's five promoted handlers add about 36k of prose.

## Tasks

### Phase 1: Pipe fix

- [x] ✅ **Task 1.1**: Escape pipes in `RuleFormatter.table_row`, tested against the real rule set (`tests/integration/test_claude_md_rule_rendering.py`).
- [x] ✅ **Task 1.2**: Release note.
- [ ] ⬜ **Task 1.3**: The owner picks the block design; this plan then closes or is superseded by the design plan.

## Success Criteria

- [x] No generated table row has more or fewer than four cells.
- [x] Release-bound consequences are in the holding area: `CLAUDE/UPGRADES/UNRELEASED/release-notes/135-claude-md-rule-table-keeps-a-pipe-in-its-cell.md`.

## Delivery & Milestones

- Pull request 319 (pipe fix), draft pull request 321 (quick option).
