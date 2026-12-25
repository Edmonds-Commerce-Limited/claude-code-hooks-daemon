# Callout: a hash joined to a word hides no write

**Plan**: 00672
**Audience**: everyone

**The guards that read which files a command writes now see a write behind a `#` that belongs to a word** (issue #842). In `echo $(date)#b > notes.md` and `echo a\ #b > notes.md` bash keeps the `#` as a part of the word and writes the file. These guards took it for the start of a comment and read nothing after it.

A `#` behind a closed subshell, as in `(make)# note`, is still a comment, as it is in bash.
