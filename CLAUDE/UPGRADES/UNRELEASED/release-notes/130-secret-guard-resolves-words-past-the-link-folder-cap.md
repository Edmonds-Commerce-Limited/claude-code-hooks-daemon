# Callout: a path through a harmless project link is no longer denied in a project with many link folders

**Plan**: 00623
**Audience**: everyone

When a project held more than 16 directories containing links, a Bash command or a written shell script that made a computed `cd` (`cd "$repo"`, `cd "$(dirname "$0")/.."`, `env -C "${repo}" ...`) and then named a path through a project link (`shellscripts/tools/run.sh` where `shellscripts/tools` is a link) was denied under `R-SECRET-BASH-MENTION` or `R-SECRET-SCRIPT-AUTHOR`, with the "moves into more than 16 existing directories" sentence and the first configured protected glob, even when the link led nowhere protected and even when no file matched any configured glob. The same command was allowed in a project with two link folders. Such a word is now resolved from every directory holding its first component, and is denied only when it really reaches a protected path, as in a smaller project. A glob, a `..`, a link loop, a directory that cannot be listed, and a project past the link scan's own cap are still denied as before.
