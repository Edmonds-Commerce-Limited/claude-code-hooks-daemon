# Callout: `git ls-files <folder>` can be piped into `xargs`

**Plan**: 00672

**Audience**: everyone

`git ls-files src | xargs grep -n x` was refused as a read of the whole working directory whenever a protected file lay anywhere in it. `secret_file_guard` now judges it by the folders written out, as it already does for `grep -l` and `find`. A list with no folder or with `.`, a pathspec with a wildcard, `git -C <dir>` and an option the guard does not know are still judged by the whole working directory. Nothing to do.
