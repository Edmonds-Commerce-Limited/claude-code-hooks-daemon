# Callout: core documents left at the old place are named

**Plan**: 00672
**Audience**: client projects

**When `plan_workflow.workflow_docs` points outside `CLAUDE/`, an install or upgrade now names each daemon-owned document that an earlier deploy left in `CLAUDE/core/` (issue #892).** Those copies are not refreshed any more, so readers sent to them get old guidance.

The daemon does not remove them, because they are tracked files of your project. Remove each one it names, and change any document that still points at it, such as your own `CLAUDE/Worktree.md`. `hooks-daemon deploy-core-docs` prints the same list.
