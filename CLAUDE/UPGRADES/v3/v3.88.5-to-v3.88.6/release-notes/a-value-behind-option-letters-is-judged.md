# Callout: a file given behind option letters is judged

**Plan**: 00672

**Audience**: everyone who hands `grep`, `git grep` or `rg` its patterns from a file

The guard judges the file given to a search also when several option letters stand in one word.
A pattern or a count in the same place, as in `grep -nm5 word a.txt`, is no file name.
