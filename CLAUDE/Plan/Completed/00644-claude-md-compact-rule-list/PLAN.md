# Plan 00644: claude md compact rule list

**Status**: Complete
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

A client reported the injected `<hooksdaemon>` block as 73% of its CLAUDE.md. On this repository the block was 149,523 bytes, most of it the "All other enforced rules" table (one padded four-column row per enforced rule, about 102k characters for 136 rows). The same table had a correctness defect: `RuleFormatter.table_row` did not escape `|`, and in GFM a pipe splits the cell even inside a code span, so R-CURL-PIPE-SHELL and other rules lost their Fix cell.

The client's owner asked for the block to be DESIGNED (progressive disclosure, data-driven, token-measured) rather than patched. The pipe fix shipped first (pull request 319). The owner and the client (ballicom) then chose option R of `DESIGN-PROGRESSIVE-DISCLOSURE.md`, the tiered block, which shipped in pull request 322 (tiers, `claude_md.rules_format`, `claude_md.hot_rules`) and pull request 333 (`claude_md.max_block_tokens`, the size notice, per-rule `block-report` advice).

## Goals

- Every table cell escapes `|`, and every generated row parses to exactly four cells (pull request 319).
- Render the block in tiers so every rule ID stays resident and the full-library block fits the 5,000-token budget (pull request 322).
- Make the budget, the size notice and the per-rule promotion advice configurable and measurable (pull request 333).

## Non-Goals

- The quick option (a flat one-line-per-rule list, measured below) was not taken. Its draft pull request 321 was closed as superseded by 322 and never merged.
- Pruning this repository's promoted handlers and collecting client telemetry: follow-ups, recorded as niggles N790 and N791 in `CLAUDE/Plan/00474-niggles-ledger-seventeen/NIGGLES.md`.

## Quick option (not taken: draft PR 321 closed as superseded, branch `claude-md-compact-rules-quick`)

- The progressive tier rendered as one `- ID: blocked -> fix` line per rule, by default (`claude_md.rules_format: list | table`).
- A `claude_md.max_block_chars` SessionStart advisory (default 45,000) and a test gate.
- Measured: this repository's CLAUDE.md fell from 149,523 to 73,919 bytes. With every library handler enabled and nothing promoted (157 rules, 48 advisories) the block is 55,467 characters as an unpadded table and 40,551 as a list (rules 33,167, advisories 5,386, intro 1,998). This repository's five promoted handlers add about 36k of prose.

## Tasks

### Phase 1: Pipe fix

- [x] ✅ **Task 1.1**: Escape pipes in `RuleFormatter.table_row`, tested against the real rule set (`tests/integration/test_claude_md_rule_rendering.py`).
- [x] ✅ **Task 1.2**: Release note.
- [x] ✅ **Task 1.3**: The owner picks the block design: option R, merged as pull request 322. Draft pull request 321 (the quick option) was closed as superseded.

### Phase 2: Tiered block (option R of DESIGN-PROGRESSIVE-DISCLOSURE.md, pull request 322)

- [x] ✅ **Task 2.1**: Every block message filed under a rule ends with `Fix:` and the `explain-rule <ID>` pointer, added once in the chain after the handler's own text, never by `verbose()`, so `explain-rule` prints no pointer to itself (design Phase 1, first and third items).
- [x] ✅ **Task 2.2**: Tiered renderer: `<hot-rules>` lines, `<enforced-handlers>` lines, one `<advisories>` line, short intro, no Why (design Phase 3).
- [x] ✅ **Task 2.3**: `claude_md.rules_format` (`tiered` default, `list`, `table`) and `claude_md.hot_rules` add/remove over the shipped `constants/claude_md_hot_rules.py` (design Phase 4, first two items).
- [x] ✅ **Task 2.4**: Full-library budget test (5,000 estimated tokens at 3.6 characters per token) and every-rule-ID-resident test (design Phase 5, first item).
- [x] ✅ **Task 2.5**: The parts that need no owner decision:
  - Footer parity on live denies: `missing_rule_pointer` in `daemon/playbook_harness.py`, applied to every passing probe in `tests/acceptance/test_playbook_harness.py`.
  - Telemetry: an `agent` field on every verdict-log line; `block-report` counts denies per rule and distinct agents (one per transcript file); `block-report --export` writes library rule IDs with counts only.
  - Token estimate (`utils/token_estimate.py`) in the docs footprint, per file and in the totals.
  - The per-prose-section 800-token advisory (design section 9) is folded into the block-size notice, which names the largest promoted prose sections. A second notice per section would repeat it.
  - Why block-report and the verdict log disagree is recorded in the design (section 2.3, item 3).
- [x] ✅ **Task 2.7**: `claude_md.max_block_tokens` (default `DEFAULT_MAX_BLOCK_TOKENS`, 5,000), which the full-library budget test now reads. Above it, a SessionStart notice names the three largest parts of the block and the setting that trims each.
- [x] ✅ **Task 2.8**: `block-report` advises `claude_md.hot_rules.add` per rule (`promotion.min_blocks` denies across `promotion.min_agents` agents). It no longer recommends promoted handlers. `min_sessions` is accepted and not read.
- [x] ✅ **Task 2.6**: Regenerate this repository's CLAUDE.md block after merge. Done: the main checkout fast-forwarded to `16bd56b4d`, the daemon restarted, and the CLAUDE.md block is tiered with `<hot-rules>` present.

### Owner questions (follow-ups, not completion blockers)

Both are tracked in the niggles ledger (`CLAUDE/Plan/00474-niggles-ledger-seventeen/NIGGLES.md`); the plan's work is done without them.

- **Q5, cross-project telemetry** (ledger entry N791; design 2.4 and 11): which client seats export with `block-report --export`, and whether sharing that file is acceptable. These wait on the answer: the `hooks-daemon` skill step that collects the exports, and regenerating `HOT_RULE_IDS` from merged data instead of this repository's numbers.
- **Q4, this repository's promoted handlers** (ledger entry N790): about 8,500 tokens of prose puts this repository's block over the 5,000 budget, so the new size notice fires at every SessionStart here. Prune the list, or raise `max_block_tokens` in `.claude/hooks-daemon.yaml`.

## Success Criteria

- [x] No generated table row has more or fewer than four cells.
- [x] Every rule ID is resident in the tiered block, and the full-library block is under 5,000 estimated tokens (`tests/integration/test_claude_md_tiered_rendering.py`).
- [x] Release-bound consequences are in the holding area: `CLAUDE/UPGRADES/UNRELEASED/release-notes/135-claude-md-rule-table-keeps-a-pipe-in-its-cell.md`, `136-claude-md-block-in-tiers.md`, `config-changes/v3.77.0.yaml` (`claude_md.rules_format`, `claude_md.hot_rules`) and `truth-changes/v3.76.0.yaml` (generated-docs).
- [x] The size budget, per-rule block-report and telemetry are in the holding area: `CLAUDE/UPGRADES/UNRELEASED/release-notes/139-claude-md-block-size-budget-and-per-rule-block-report.md` and `config-changes/v3.77.0.yaml` (`claude_md.max_block_tokens`, `claude_md.promotion.min_agents`).

## Delivery & Milestones

- Pull request 319 (pipe fix, merged), pull request 321 (quick option, closed as superseded, never merged), pull request 322 (tiered block, merged), and pull request 333 (Tasks 2.5, 2.7 and 2.8, merged as `16bd56b4d`).
