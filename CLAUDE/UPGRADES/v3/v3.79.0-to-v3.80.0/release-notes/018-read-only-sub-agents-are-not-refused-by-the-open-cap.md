# Callout: a read-only sub-agent is not refused by the open-branch cap

**Plan**: 00665
**Audience**: everyone

While the open pool was over `branches.wip.cap`, every Agent or Task dispatch was refused, including a dispatch that creates no branch.

A dispatch is now judged against the cap only when it can create a branch:

- a dispatch with `isolation: "worktree"` always counts, because it gets a branch of its own;
- a dispatch without isolation counts when its agent type has a write-capable tool (`Write`, `Edit`, `NotebookEdit` or `Bash`), read from the `tools:` line of `.claude/agents/<type>.md`, or from the built-in types `Explore`, `Plan` and `claude-code-guide`, which have none;
- an agent definition with no `tools:` line (it inherits every tool), an unreadable definition, an unknown type and a dispatch with no type all still count.

A new plan is still refused over the cap as before.
