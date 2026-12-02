# Callout: a glob whose match is a protected file is denied in a written script and outside the project

**Plan**: 00623
**Audience**: everyone

A shell script written with `Write`/`Edit` (`R-SECRET-SCRIPT-AUTHOR`) that globbed a protected file through no link (`cat *` beside one, `ke?s/*`, `.vau*/*`, a brace list such as `k{e,x}ys/*`) was allowed, though the same line as a Bash command was denied. The script route now also matches its globs against the protected files that exist, as the Bash route does; that check only adds findings, so a grep/rg/find filter value naming a protected file stays denied in a script exactly as before.

An extglob (`+(k)eys/*`, `@(keys)/*`, `?(k)eys/*`, `!(x)/*`) is now expanded on both routes and its matches judged by path, whether or not `shopt -s extglob` appears.

A glob that can leave the project (absolute, holding `..` anywhere, including after a wildcard as in `k*/../../x/*`, or read after a `cd` to a directory outside it) is now expanded from each directory the command may run in, and every match outside the project is judged by its real path. `cat ../x/*`, `cd /x && cat s*/*` and `cd k && cat ../../x/*` are denied when a match is protected. Such a glob holding `**`, or one whose expansion passes the 4096 match/listing caps, is denied without being expanded.

Not changed: inside the project a glob is judged by the protected-file index, which deliberately does not judge a glob that names no place (`*/*`, `**/*`, `<project>/*/*`), so those stay allowed even beside a protected file two levels down. The same shape over a directory outside the project (`/x/*/*`) is denied when a match is protected. A glob that matches no protected file is still allowed; `ls *` in a folder holding a protected file is denied, because its expansion names that file.
