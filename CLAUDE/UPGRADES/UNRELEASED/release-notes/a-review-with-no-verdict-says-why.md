# Callout: a branch review that gives no verdict says why

**Plan**: 00665
**Audience**: everyone

**A reviewer's verdict could be lost without a word** (issue #903). The recorder compares a reviewer's reply with the end of its transcript. Claude Code writes one message as several records, and the recorder read only the last one. A reply in more than one part therefore never matched, and its verdict was not recorded.

- The recorder reads the whole last message. Blank lines and whitespace at the end of a line no longer count as a difference. Any other difference still does.
- Each stop that records no verdict is a warning in the daemon log, with its cause: `reply-mismatch`, `unfinished-transcript`, `damaged-transcript`, `unparseable-reply`, `uncited-complete`, or no matching request. A mismatch gives both lengths, the first position that differs, and the tool the reviewer ended in, if any. The reviewer's text is never logged.
- When `delete-branch` finds no verdict for a tip, it names the last review of it that ended without one, and the cause.
