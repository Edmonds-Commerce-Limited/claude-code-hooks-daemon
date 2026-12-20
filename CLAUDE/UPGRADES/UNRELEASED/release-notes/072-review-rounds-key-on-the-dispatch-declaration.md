# Callout: review rounds are counted against what the dispatch declares, not a plan it cites

**Plan**: none (GitHub #1002)
**Audience**: coordinators who dispatch review agents with `review_round_advisor` enabled

`review_round_advisor` counted a review dispatch against the first plan number anywhere in its description or prompt. So unrelated reviews that cited the same plan as background were added up on that plan, and the round-4 advisory fired for work that was never that plan's.

The key now follows the dispatch declaration:

- **A declared plan-folder path** (for example `CLAUDE/Plan/00500-parser/subagent-reports/`): the key is that plan, even when another plan is cited first.
- **A "not plan work" declaration:** the dispatch is never counted against a plan. The key is the issue named on the declaration line (`issue-12`), or else a `worktree-...` branch the prompt names. With neither, the dispatch is not counted.
- **No declaration:** the key is chosen as before, from the first plan mention or else a work branch.
