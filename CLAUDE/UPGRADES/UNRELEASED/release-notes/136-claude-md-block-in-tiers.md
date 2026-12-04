# Callout: the CLAUDE.md block is tiered, and every block message carries its fix

**Plan**: 00644
**Audience**: everyone

The `<hooksdaemon>` block the daemon writes into `CLAUDE.md` no longer lists every enforced rule as a padded table row. By default (`claude_md.rules_format: tiered`):

- the most-denied rules keep one `ID: blocked - fix` line each;
- every other enforcing handler is one `key: blocked [rule IDs]` line;
- advisory handlers are one line of names;
- each tier sits in an XML section tag (`<hot-rules>`, `<enforced-handlers>`, `<advisories>`) and the intro is shorter.

Every rule ID is still in the block, and `claude_md.promotion.promoted_handlers` keeps its meaning. With every library handler enabled and nothing promoted the block falls from about 129,000 to about 17,000 characters.

A rule's Why and, for rules that are not hot, its Fix are no longer in the block. Every block message filed under a rule now carries `Fix: <fix>` and the `explain-rule <ID>` command, after the handler's own text and before the `To disable:` line. This includes the first block message for a rule in a session.

`claude_md.hot_rules.add` and `remove` adjust the shipped hot list. `rules_format: list` (one line per rule) and `table` (the previous table) are kept for one release cycle. See "Rule tiers in the CLAUDE.md block" in `docs/guides/CONFIGURATION.md`. The block is regenerated at the first daemon restart after the upgrade.
