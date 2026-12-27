# Callout: a file given behind option letters is judged

**Plan**: 00672

**Audience**: everyone who hands `grep`, `git grep` or `rg` its patterns from a file

The secret file guard judges the file behind `-f` also when other option letters stand in front
of it in the same word, as in `grep -nfpatterns.txt a.txt`. A pattern or a count in the same
place, as in `grep -nm5 word a.txt`, is no file name.
