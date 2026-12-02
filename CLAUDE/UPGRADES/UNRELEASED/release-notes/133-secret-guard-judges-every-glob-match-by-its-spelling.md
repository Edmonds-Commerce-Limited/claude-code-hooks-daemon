# Callout: a glob whose match is a protected file is denied in a written script too

**Plan**: 00623
**Audience**: everyone

A shell script written with `Write`/`Edit` (`R-SECRET-SCRIPT-AUTHOR`) that globbed a protected file through no link (`cat *` beside one, `ke?s/*`, `.vau*/*`, a brace list such as `k{e,x}ys/*`) was allowed, though the same line as a Bash command was denied: the script route now matches globs against the protected files that exist, as the Bash route does. An extglob (`+(k)eys/*`, `@(keys)/*`, `?(k)eys/*`, `!(x)/*`) is now judged on both routes by expanding it and checking every match, whether or not `shopt -s extglob` appears. An absolute glob over a directory outside the project (`cat /some/dir/*`) has every match checked too. A glob that matches no protected file is still allowed; `ls *` in a folder holding a protected file is denied, because its expansion names that file.
