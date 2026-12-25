# Callout: the refusal to delete a protected branch names the setting

**Plan**: 00672

**Audience**: operators

**`delete-branch` and the removal vote say which entry of which setting keeps a branch (issues #1053 and #808).** The refusal said only that the branch is protected or exempt. It now names the entry, for example `main` in `branches.protected_names`, or the glob in `branches.exempt` that covers a bot's branch. What is kept has not changed: a stray branch named `main` in a repository with another default can be removed once the owner takes `main` out of that list.
