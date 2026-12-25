# Callout: `grep -rl x src | xargs …` is judged by `src`, not by the whole project

**Plan**: 00672
**Audience**: everyone

**A search that lists file names can be piped into `xargs` when the folder it searches holds no protected file** (issue #1167). `secret_file_guard` knew the roots of `find` only, so `grep -rl x src | xargs grep -n y` was refused as a read of the whole working directory whenever a protected file lay anywhere in it.

This holds for `grep`, `git grep` and `rg` with an option that prints names (`-l`, `--files-with-matches`, and `-L` where it means "files without a match") and at least one folder written out.

**Still judged by the whole working directory:** a search with no folder or with `.`, one that prints lines, an option the guard does not know, a `git grep` pathspec with a wildcard, and any other producer (`ls`, `echo`, `git ls-files`).
