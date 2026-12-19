# Callout: landing the original commits is no longer refused because of a later, marked copy

**Plan**: none (GitHub #793)
**Audience**: operators

For every project that lands topics by merge commit: the re-landing check (`R-GIT-PUSH-RELANDED-TOPIC`) no longer refuses to land a branch's original commits just because another branch holds a later cherry-picked copy of them, when that copy was made with `git cherry-pick -x` and its trailer names the original.

A copy with no such trailer cannot be told apart from an original that was rebased after a copy was made, so that push is still refused. The refusal now says which way round it may be. When the held commit was committed later, it says to retire the other branch only if that commit was cherry-picked from the one being pushed, and to merge it if it is a rebased or rebuilt topic. It no longer advises merging what may be the copy. A copy committed after its original and pushed is refused as before (GitHub #793).

Not covered: when the check runs from a git repository nested inside the project, the branch-removal commands the refusal points to act on the project's own repository, not the nested one (GitHub #793, comment).
