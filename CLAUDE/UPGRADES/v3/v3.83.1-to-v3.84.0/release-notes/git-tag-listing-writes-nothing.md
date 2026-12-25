# Callout: a git tag listing with a pattern writes nothing

**Plan**: 00672

**Audience**: everyone

**`write_protected_paths` no longer refuses `git tag -l`, `git reflog` and `git show-branch` with a quoted pattern (issue #819).** The pattern names tags or branches, not files, as it already did for `git branch --list`. A listing sent into a protected file is refused as before.
