# Callout: Names handed by `xargs` to `git describe` and its like are allowed

**Plan**: 00672

**Audience**: everyone

`git log --format=%H -- <file> | xargs -r -n1 git describe --contains` was refused as a read of a protected file when the current folder held one. `git describe`, `name-rev`, `rev-parse`, `rev-list`, `merge-base`, `branch`, `ls-files`, `ls-tree` and `check-ignore` take what they are handed as names and open no file, so `xargs` and `find -exec` may run them. Any other git command there is judged as before. Nothing to do.
