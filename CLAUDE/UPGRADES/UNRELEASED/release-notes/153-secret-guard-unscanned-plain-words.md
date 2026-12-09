# Callout: secret_file_guard no longer denies plain words after a computed cd in a large project

**Plan**: 00474
**Audience**: everyone

Addresses #607. In a project whose link scan stops at its directory-link bound, a
computed `cd` (the standard `SCRIPT_DIR="$(cd "$(dirname ...)" && pwd)"` line) no
longer makes every later word a denial: once the link index has named every link
path, only a word that could still reach a protected file is denied (a path, a
`..`, a glob, a protected name, or the name of a link or of a directory holding
one); numbers, flags and other plain words pass. A `cd` inside a single-quoted
`grep` argument (`grep -nE 'cd |pushd' f`) is no longer read as a move. Before
the index is built, or past its link-path cap, every relative word read after
such a move is still denied, as a link there may be called anything.
