# Callout: cli check audits CLAUDE_CODE_AUTO_COMPACT_WINDOW against its documented grammar

**Plan**: 00428
**Audience**: everyone

`cli check` now reports `CLAUDE_CODE_AUTO_COMPACT_WINDOW` as a ninth line of the Claude Code configuration audit (issue 46). It follows only what Claude Code's own documentation says. Unset is not a warning. A plain token count of 100000 or more is reported as fine, with no ceiling. A count below 100000, or a value that is not a token count, warns that Claude Code will not honour it. A `k` or `M` suffix such as `200k` is fine on Claude Code 2.1.304 or later, warns when the installed version is known to be older, and is reported without a warning when the version cannot be read. A value that is fine, or unset, is informational and is not counted in the score; only a warning is.
