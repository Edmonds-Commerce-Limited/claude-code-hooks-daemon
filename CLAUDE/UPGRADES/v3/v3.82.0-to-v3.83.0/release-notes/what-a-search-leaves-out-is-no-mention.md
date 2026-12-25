# Callout: naming a protected file to leave it out of a search is not refused

**Plan**: 00672
**Audience**: everyone

**A search that names a protected file only to exclude it is no longer refused for that name** (issue #842). These forms count: `grep --exclude=NAME` and `--exclude-dir=NAME`, `rg -g '!NAME'` and `--glob '!NAME'`, git's `':!NAME'`, and `find -not -name NAME` and `-name NAME -prune -o`.

So `grep -r foo . --exclude=NAME` and `rg foo -g '!NAME'` are allowed over a folder whose protected files are all left out.

**Still refused:** a search that reaches a protected file the exclusion does not cover, or that brings one back with a later option; `find … -not -name NAME -exec cat` over a folder that holds a protected file; and a `find` whose negated test stands beside `-o`, a comma or a group.
