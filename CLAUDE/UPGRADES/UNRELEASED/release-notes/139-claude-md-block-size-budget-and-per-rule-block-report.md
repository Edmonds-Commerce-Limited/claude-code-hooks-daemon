# Callout: the CLAUDE.md block has a size budget, and block-report advises on hot rules

**Plan**: 00644
**Audience**: everyone

- **Size budget.** `claude_md.max_block_tokens` (default 5,000 estimated tokens, characters divided by 3.6) is checked at every SessionStart. A block over it gets a notice naming its three largest parts and the setting that trims each, usually a promoted handler's prose. It never blocks.
- **block-report counts per rule and per agent.** `hooks-daemon block-report` now counts denies per rule ID as well as per handler, and counts distinct agents (the main session and each sub-agent transcript separately). Its advice moved from `promotion.promoted_handlers` to `claude_md.hot_rules.add`: a rule at or over `promotion.min_blocks` denies and the new `promotion.min_agents` agents (defaults 5 and 2) is suggested. `promotion.min_sessions` is still accepted and no longer read, because sub-agents share their parent's session.
- **block-report --export** writes `block-report-export.json`: library rule IDs with deny and agent counts, first and last seen, and the daemon version. Nothing else (no paths, session or agent IDs, or text). The daemon never sends it anywhere.
- **The verdict log records the agent.** Each `verdicts.jsonl` line carries `agent`: the hook payload's `agent_id`, or `null` for the main thread.
- **The docs footprint shows estimated tokens** beside bytes for every instruction file and in the totals.
