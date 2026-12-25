# Callout: the generated documents can be refreshed in a linked worktree

**Plan**: 00672
**Audience**: projects that keep the main checkout on the home branch and work in linked worktrees

**`regenerate-docs --project-root <worktree>` works in a linked worktree of a client project** (issue #1151). It stopped with "hooks-daemon not installed at", because the daemon is a git-ignored folder that only the main checkout has. On the home branch the command is refused, so such a project could refresh its `CLAUDE.md` block nowhere.

Run it from the main checkout, with the daemon installed there, and commit the result on the worktree's branch. No daemon is installed, started or stopped, and the main checkout does not change. `generate-docs` works the same way. The refusal on the home branch now names this form.
