# Callout: a skill script run in a linked worktree names the checkout with the daemon

**Plan**: 00672

**Audience**: client projects

**The `hooks-daemon` skill no longer advises a reinstall in a linked worktree (issue #953).** A worktree has the tracked config and not the daemon, which git ignores. The scripts now say so and name the main checkout to run them from.
