# Callout: a glob whose match is a protected file is denied in a written script and outside the project

**Plan**: 00623
**Audience**: everyone

A shell script written with `Write`/`Edit` (`R-SECRET-SCRIPT-AUTHOR`) that globbed a protected file through no link (`cat *` beside one, `ke?s/*`, `.vau*/*`, a brace list such as `k{e,x}ys/*`) was allowed, though the same line as a Bash command was denied. The script route now also matches its globs against the protected files that exist, as the Bash route does; that check only adds findings, so a grep/rg/find filter value naming a protected file stays denied in a script exactly as before.

An extglob (`+(k)eys/*`, `@(keys)/*`, `?(k)eys/*`, `!(x)/*`) is now expanded on both routes and its matches judged by path, whether or not `shopt -s extglob` appears.

A glob that can leave the project (absolute, holding `..` anywhere, including after a wildcard as in `k*/../../x/*`, or read after a `cd` to a directory outside it) is now expanded from each directory the command may run in, and every match outside the project is judged by its real path. `cat ../x/*`, `cd /x && cat s*/*` and `cd k && cat ../../x/*` are denied when a match is protected. The matches are read as bash reads them. A wildcard skips dot names unless `dotglob` may be on: the command runs `shopt`, `-O`, `GLOBIGNORE`, `BASHOPTS`, `source` or `eval`, or a shell snapshot turns `dotglob` on. A bare `**` descends every directory below unless bash's defaults are known, in which case it is read as `*`. An expansion past the 4096 match/listing caps is denied.

Not changed: a glob that names no place is not judged by match: one ending in `/` (directories only), and a relative one that starts with a wildcard-only part and goes deeper (`*/*`, `**/*`), inside or outside the project, as the protected-file index has always ruled. Inside the project `<project>/*/*` is also exempt by that rule, so these stay allowed even beside a protected file two levels down. An absolute glob over a directory outside the project (`/x/*/*`) is not exempt and is denied when a match is protected. A glob that matches no protected file is still allowed; `ls *` in a folder holding a protected file is denied, because its expansion names that file.
