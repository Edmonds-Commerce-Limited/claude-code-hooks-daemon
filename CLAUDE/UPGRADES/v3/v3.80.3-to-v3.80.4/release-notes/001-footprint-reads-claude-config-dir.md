# Callout: The instruction footprint reads user scope from CLAUDE_CONFIG_DIR

**Plan**: none (GitHub #799)
**Audience**: operators

`docs-qa --footprint`, and the `docs-optimise` proposal built on it, now read user-scope instructions from Claude Code's config directory: `$CLAUDE_CONFIG_DIR` when it is set, else `~/.claude`.

For a session that sets the variable, the user-scope `CLAUDE.md` and `rules/` in that directory are counted. `~/.claude/CLAUDE.md` and `~/.claude/rules/` are no longer counted on their own, because Claude Code can stop loading them when the variable is set. A `~/.claude` file that an instruction file imports with `@~/...` is still counted.

Without `CLAUDE_CONFIG_DIR` the footprint is unchanged.
