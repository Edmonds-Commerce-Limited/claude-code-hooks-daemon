# Callout: the letters of a search option are not read as a file name

**Plan**: 00672

**Audience**: everyone who protects files with `secret_file_guard`

No longer refused: `grep -nl word file`, and the same with `git grep` or `rg`, in a project that
holds a link called `l` to a protected file. The letter is an option there. A letter behind an
option that takes a file, as in `grep -fl`, is still read as one. Nothing to do.
