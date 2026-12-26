# Callout: The commit gates read `git stage` as `git add`

**Plan**: 00672

**Audience**: everyone

`git stage` is git's own second name for `git add`. The gates that judge what a commit records now follow it in `git stage <path> && git commit`, as they do `git add`. Nothing to do.
