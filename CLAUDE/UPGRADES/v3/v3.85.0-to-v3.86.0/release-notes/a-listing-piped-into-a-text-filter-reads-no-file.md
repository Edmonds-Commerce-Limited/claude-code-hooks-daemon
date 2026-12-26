# Callout: A listing piped into a text filter reads no file

**Plan**: 00672

**Audience**: client projects

**`ls -l /proc/*/cwd | grep workspace` is no longer refused by the guard for quarantined files** (issue #1186). `ls`, `stat` and `readlink` print names, never the content of a file, so a pipe into `grep`, `sort`, `wc`, `cut`, `head` or another plain text filter now gets the same answer as the listing alone.

**Still refused** for a quarantined file: a pipe that can turn a name into a read, such as `| xargs cat`, `| sh` or a loop.

If you reported this, please try it on this version and say on the issue whether it is solved.
