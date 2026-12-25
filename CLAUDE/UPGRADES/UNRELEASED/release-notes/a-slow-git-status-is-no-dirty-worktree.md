# Callout: A slow git status is no dirty worktree

**Plan**: 00672
**Audience**: projects that remove branches after a vote

**`delete-branch` waits for a slow `git status` in the worktree that holds the branch** (issue #1116). The check had five seconds and then refused a clean worktree as "dirty or unreadable". It is repeated once with sixty seconds, as in the other worktree checks. A status that still gives no answer is refused as timed out, with the number of seconds, and one that fails is refused with the message of git. Neither text says "dirty".

The switch that detaches the worktree, and the one that puts it back, have sixty seconds too, so a loaded host does not cut one half way. A worktree with a real change stays refused.
