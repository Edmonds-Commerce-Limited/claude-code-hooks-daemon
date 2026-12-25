# Callout: an older daemon leaves a newer CLAUDE.md block alone

**Plan**: 00672

**Audience**: client projects

**A daemon older than `daemon.expected_version` no longer rewrites the `<hooksdaemon>` block in `CLAUDE.md` (issue #864).** After a pull that brought an upgrade, a clone that was not synced yet still ran the old daemon, which put its older text back at every restart and told the session to commit it.

The old daemon now leaves the block as it is and logs why. If its text is already in the working tree, the session is told not to commit it. Once the clone is synced (`/hooks-daemon provision`), the new daemon writes the block as before. `regenerate-docs` still writes on request, and a project without `expected_version` sees no change.
