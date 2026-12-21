# Callout: review rounds are counted against what the dispatch declares, not a plan it cites

**Plan**: none (GitHub #1002)
**Audience**: client projects

For coordinators who dispatch review agents with `review_round_advisor` enabled: `review_round_advisor` counted a review dispatch against the first plan number anywhere in its description or prompt. So unrelated reviews that cited the same plan as background were added up on that plan, and the round-4 advisory fired for work that was never that plan's.

The key now follows the dispatch declaration:

- **A "not plan work" declaration:** the dispatch is never counted against a plan, not even one whose file the prompt cites as context. The key is the issue named on the declaration line (`issue-12`), or else a `worktree-...` branch the prompt names. With neither, the dispatch is not counted.
- **A plan-folder path** (a five-digit folder such as `CLAUDE/Plan/00500-parser/`): the key is that plan, even when another plan is mentioned by number first. A numbered directory like `docs/02-setup/` is not a plan folder.
- **No declaration:** the key is chosen as before, from the first plan mention or else a work branch.
