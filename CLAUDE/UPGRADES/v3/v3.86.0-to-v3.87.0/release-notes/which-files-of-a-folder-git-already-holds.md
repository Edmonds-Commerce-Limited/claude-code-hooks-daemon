# Callout: `files-in-git` says which files of a folder git already holds

**Plan**: 00672
**Issue**: #1139

**Audience**: everyone

`hooks-daemon files-in-git <folder>...` prints one line per file: on a remote branch (with the commit and the path there), only in local git, not in git, or not checked. It compares by content, so a renamed copy is found, and an object no branch or tag reaches does not count. `--json` prints the same as data.

It never prints content. A protected or quarantined file, a link and a git folder inside are listed as not checked and never opened, and the other files are still judged. Remote branches count as they were last fetched. It exits 0 when every file is on a remote branch, 1 when some are not, and 2 when it cannot tell.

The refusal of a hash over a folder that holds a quarantined file now names this command.
