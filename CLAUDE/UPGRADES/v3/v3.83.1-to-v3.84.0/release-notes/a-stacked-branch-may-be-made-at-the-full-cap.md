# Callout: a branch that joins a stack may be made at the full cap

**Plan**: 00672
**Audience**: everyone

**At the open branch cap, a branch cut from the tip of one open branch is allowed while the stack stays within `branches.wip.stack_max_depth`** (issue #1169). Such a stack counts once, so the count stays as it is. Until now `branch_creation_guard` refused the branch and then counted the same pair as one.

**Still refused at the cap**, with the cap, the count and the ways on named:

- a branch that joins no stack, such as one cut from the default branch or from a commit below a tip
- one that would make the stack deeper than the setting allows
- a second branch cut from the same tip, also while the first has no commit of its own yet
- a second new branch in the same command
- one whose start the command does not settle, such as `git switch a && git switch -c b`. Name the start: `git switch -c b a`

The cap itself does not change. An Agent dispatch and a new plan are judged as before.
