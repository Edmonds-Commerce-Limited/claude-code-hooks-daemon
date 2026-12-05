# Callout: a file removed while the docs index rebuilds no longer crashes the post-merge report

**Plan**: 00474
**Audience**: operators

The documentation index lists its files first and reads them after. A file
removed in between, as a `git merge` moving a plan folder does when the merge
runs in the background, raised an error, and the post-merge QA report crashed
and blocked the tool call for safety. Such a file is now logged and left out of
the index, as the per-edit check already did.
