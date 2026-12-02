# Callout: the CLAUDE.md block lists enforced rules one line each, and is size-checked

**Plan**: 00644
**Audience**: everyone

The injected `<hooksdaemon>` block's "All other enforced rules" section is now one `ID: blocked -> fix` line per rule instead of a padded four-column table, which cut that section by about three quarters (this repository's CLAUDE.md, which is all block, went from 149,523 to 73,919 bytes; a default install with every handler on and nothing promoted is about 40,500 characters). The reason for each rule is still one `explain-rule <ID>` away, and promoted handlers' guidance is unchanged. `claude_md.rules_format: table` restores the table, which now escapes `|` in its cells, so a rule such as R-CURL-PIPE-SHELL no longer loses its Fix column. A new `claude_md.max_block_chars` (default 45,000; `0` turns it off) adds a SessionStart advisory when the generated block is larger. The block regenerates, and auto-commits on the home branch, at the first daemon restart after the upgrade.
