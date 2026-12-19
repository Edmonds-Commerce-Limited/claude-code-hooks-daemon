# Callout: an authorised release dispatches its own agents over the branch cap

**Plan**: none (GitHub #780)
**Audience**: operators

Over the open-branch cap, `R-BRANCH-WIP-CAP` refused every sub-agent dispatch that could write, including the release agent and the independent review an authorised release needs. The release is what lands the queued work and brings the pool back under the cap, so the cap blocked the work that would relieve it. While `untracked/release-state.json` records a release version, a dispatch with no worktree isolation now passes the cap. An isolated dispatch gets a branch of its own and is still refused, and an unreadable release state exempts nothing.

The refusal also names the dispatches that still pass: the built-in `claude-code-guide` type, or a project agent in `.claude/agents/` whose tools are only Read, Glob, Grep, WebFetch, WebSearch and Bash. A review or diagnosis at the cap goes to one of those. The built-in `Explore` and `Plan` types are still capped: their tool set is not provably read-only.
