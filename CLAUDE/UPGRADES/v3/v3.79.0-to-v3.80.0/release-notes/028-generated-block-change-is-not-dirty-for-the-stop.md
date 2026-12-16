# Callout: a change inside the generated CLAUDE.md block no longer holds a stop

**Plan**: 00665
**Audience**: everyone

The daemon rewrites the `<hooksdaemon>` ... `</hooksdaemon>` block of CLAUDE.md identically on every restart, so a diff confined to it is not work. The stop guard now reads a worktree whose only change is inside those markers as clean, in single-branch mode and every other mode.

Anything else is still dirty: a change to any other file, one character outside the markers in CLAUDE.md, a block added or removed, or a diff the guard cannot read.
