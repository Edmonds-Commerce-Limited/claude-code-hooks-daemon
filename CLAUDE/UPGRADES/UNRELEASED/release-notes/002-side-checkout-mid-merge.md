# Callout: taking one side of a conflicted file during a merge is no longer refused

**Plan**: none
**Audience**: operators

`git checkout --ours <path>` and `git checkout --theirs <path>` on a conflicted file are no longer refused (R-GIT-CHECKOUT-DISCARD) when a merge, cherry-pick, revert or rebase is stopped on the conflict and the file holds only the conflict text git itself wrote.

The guard reproduces that text from the three index stages with `git merge-file` and compares it byte for byte with the file. A conflicted file you have edited by hand is still refused, and so is any other shape: no operation in progress, a merged path, a directory or glob operand, a commit before the paths, a modify/delete or add/add conflict, and a path with a merge driver or a conversion setting (`core.autocrlf`, `core.eol`, `merge.renormalize`, or a `merge`, `text`, `eol`, `filter`, `ident` or `working-tree-encoding` attribute).
