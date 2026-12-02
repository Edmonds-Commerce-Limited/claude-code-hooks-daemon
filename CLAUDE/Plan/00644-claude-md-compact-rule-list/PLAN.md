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

- Choosing the block's design: `DESIGN-PROGRESSIVE-DISCLOSURE.md` recommends option R, which Phase 2 implements on pull request 322; the owner decides between it and the quick option at review. Nothing of the quick option lands before then.

## Quick option (parked as draft PR 321, branch `claude-md-compact-rules-quick`)

- The progressive tier rendered as one `- ID: blocked -> fix` line per rule, by default (`claude_md.rules_format: list | table`).
- A `claude_md.max_block_chars` SessionStart advisory (default 45,000) and a test gate.
- Measured: this repository's CLAUDE.md fell from 149,523 to 73,919 bytes. With every library handler enabled and nothing promoted (157 rules, 48 advisories) the block is 55,467 characters as an unpadded table and 40,551 as a list (rules 33,167, advisories 5,386, intro 1,998). This repository's five promoted handlers add about 36k of prose.

## Tasks

### Phase 1: Pipe fix

- [x] ✅ **Task 1.1**: Escape pipes in `RuleFormatter.table_row`, tested against the real rule set (`tests/integration/test_claude_md_rule_rendering.py`).
- [x] ✅ **Task 1.2**: Release note.
- [ ] ⬜ **Task 1.3**: The owner picks the block design; this plan then closes or is superseded by the design plan.

### Phase 2: Tiered block (option R of DESIGN-PROGRESSIVE-DISCLOSURE.md, pull request 322)

- [x] ✅ **Task 2.1**: Every block message filed under a rule ends with `Fix:` and the `explain-rule <ID>` pointer, added once in the chain after the handler's own text, never by `verbose()`, so `explain-rule` prints no pointer to itself (design Phase 1, first and third items).
- [x] ✅ **Task 2.2**: Tiered renderer: `<hot-rules>` lines, `<enforced-handlers>` lines, one `<advisories>` line, short intro, no Why (design Phase 3).
- [x] ✅ **Task 2.3**: `claude_md.rules_format` (`tiered` default, `list`, `table`) and `claude_md.hot_rules` add/remove over the shipped `constants/claude_md_hot_rules.py` (design Phase 4, first two items).
- [x] ✅ **Task 2.4**: Full-library budget test (5,000 estimated tokens at 3.6 characters per token) and every-rule-ID-resident test (design Phase 5, first item).
- [ ] ⬜ **Task 2.5** (deferred): Acceptance-playbook parity test for the footer; telemetry (design Phase 2); footprint token column.
- [ ] ⬜ **Task 2.7** (deferred): `claude_md.max_block_tokens` and its SessionStart advisory (design section 9). The 5,000 budget is a test constant today (`tests/integration/test_claude_md_tiered_rendering.py`), not config.
- [ ] ⬜ **Task 2.8** (deferred): Move `block-report`'s promote/demote advice from `promoted_handlers` to `hot_rules`, counted per rule by distinct agents (design section 7). It still advises on `promoted_handlers`.
- [ ] ⬜ **Task 2.6**: Regenerate this repository's CLAUDE.md block after merge (the daemon restart on main does it).

## Success Criteria

- [x] No generated table row has more or fewer than four cells.
- [x] Every rule ID is resident in the tiered block, and the full-library block is under 5,000 estimated tokens (`tests/integration/test_claude_md_tiered_rendering.py`).
- [x] Release-bound consequences are in the holding area: `CLAUDE/UPGRADES/UNRELEASED/release-notes/135-claude-md-rule-table-keeps-a-pipe-in-its-cell.md`, `136-claude-md-block-in-tiers.md`, `config-changes/v3.77.0.yaml` (`claude_md.rules_format`, `claude_md.hot_rules`) and `truth-changes/v3.76.0.yaml` (generated-docs).

## Delivery & Milestones

- Pull request 319 (pipe fix, merged), draft pull request 321 (quick option), pull request 322 (tiered block).
