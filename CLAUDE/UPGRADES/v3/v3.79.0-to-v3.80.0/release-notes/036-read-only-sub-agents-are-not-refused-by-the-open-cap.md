# Callout: a read-only sub-agent is not refused by the open-branch cap

**Plan**: 00665
**Audience**: everyone

While the open pool was over `branches.wip.cap`, every Agent or Task dispatch was refused, including a dispatch that creates no branch.

A dispatch is now judged against the cap only when it can create a branch:

- a dispatch with `isolation: "worktree"` always counts, because it gets a branch of its own;
- a dispatch without isolation is exempt only when its agent type lists an explicit, non-empty `tools:` in `.claude/agents/<type>.md` and every entry (its name before any `(`) is `Read`, `Glob`, `Grep`, `WebFetch` or `WebSearch`; the built-in type `claude-code-guide` is exempt on the same terms, while `Explore` and `Plan` hold `Bash` and count;
- anything else counts: a missing `tools:` line (it inherits every tool), `*`, an empty list, any other tool name (`Bash(git:*)`, `MultiEdit`, an MCP tool), an unreadable definition, an unknown type and a dispatch with no type. A definition file named like a built-in is judged by its own tools.

A new plan is still refused over the cap as before.
