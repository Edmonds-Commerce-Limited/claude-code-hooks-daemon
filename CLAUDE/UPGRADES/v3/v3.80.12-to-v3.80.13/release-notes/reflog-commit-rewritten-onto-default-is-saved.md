# Callout: a reflog-only commit whose patch the default already carries is no longer reported

**Plan**: none (GitHub #832)
**Audience**: operators

The stop guard and `worktree-reap` reported a commit held only by a detached worktree's HEAD reflog even when the default branch already carried the same patch, if the commit had been rebuilt on a parent past the commit that landed it (the default's copy then sits before the merge-base, which the comparison never looked at). The comparison now also reads the default's recent history (bounded to 50 commits touching the same paths) and counts the commit as saved when one of them has exactly the same patch text. The comparison is still whitespace-exact: a commit that differs only in whitespace is still reported, and so are a conflicted, octopus or hand-altered merge and any commit whose comparison git cannot read.
