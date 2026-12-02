# Callout: a plain glob is no longer denied in a project with many link folders

**Plan**: 00623
**Audience**: everyone

When a project held more than 16 directories containing links, a Bash command or a written shell script that made a computed `cd` and then used a plain glob (`*`, `*.bats`, `tests/*.sh`, `for f in *; do`) was denied under `R-SECRET-BASH-MENTION` or `R-SECRET-SCRIPT-AUTHOR`, naming the first configured protected glob, even when no match led anywhere protected. The same script was allowed in a project with two link folders. Such a glob is now expanded from every directory holding an entry its first part matches, and every match is judged by its own spelling and, through a link, by its real path. A glob whose match is a protected file, behind a link or not, is denied. A glob reaching a protected file through a link is still denied, and so are a `..`, a link loop, a directory that cannot be listed, an expansion past the glob match and listing caps, and a project past the link scan's own cap.
