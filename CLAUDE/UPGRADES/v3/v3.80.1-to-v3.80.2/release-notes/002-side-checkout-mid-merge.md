# Callout: taking one side of a conflicted file during a merge is no longer refused

**Plan**: none
**Audience**: operators

`git checkout --ours <path>` and `git checkout --theirs <path>` on a conflicted file are no longer refused (R-GIT-CHECKOUT-DISCARD) when a merge, cherry-pick, revert or rebase is stopped on the conflict and the file holds only the conflict text git itself wrote.

The guard reproduces that text from the three index stages with `git merge-file` and compares it byte for byte with the file. The marker labels are derived from git's own state, never read from the file, so a note typed onto a marker line makes the file differ and the checkout is refused. Derived forms: `HEAD` for ours; for a merge, the branch named in `MERGE_MSG` (which must resolve to `MERGE_HEAD`) and the abbreviated single merge base under `diff3`/`zdiff3`; for a cherry-pick, a revert and a `rebase-merge` rebase, `<short sha> (<subject>)` with `parent of` where git writes it.

A conflicted file you have edited by hand is still refused, and so is any other shape: no operation in progress, a merged path, a directory or glob operand, a commit before the paths, a modify/delete or add/add conflict, a merge that was not of one plainly named branch (custom `-m`, a commit id, a tag, an octopus, several common ancestors), an `am`-backend rebase, an unknown `merge.conflictStyle`, and a path with a merge driver or a conversion setting (`core.autocrlf=true`, `core.eol`, `merge.renormalize`, or a `merge`, `text`, `eol`, `filter`, `ident` or `working-tree-encoding` attribute). `core.autocrlf=input` converts only on add, never on checkout, so it does not refuse.
