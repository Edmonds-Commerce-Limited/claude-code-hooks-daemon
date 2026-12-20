# Callout: the spent-deadline re-check judges a path-named reader and find -exec

**Plan**: none (GitHub #996)
**Audience**: operators

When `secret_file_guard` or `quarantine_artefact_read_guard` runs out of time, it still denies a read that the in-memory protected-file index places under a literal operand, without walking the filesystem (the v3.80.11 re-check for #994). Two shapes slipped that re-check and were allowed with the could-not-judge advisory, although the full evaluation denies them:

- a reader named by its path, such as `/usr/bin/grep -r x <dir>` or `/bin/cat <dir>/*`. It was read as a script run, which the secret guard does not judge; it is now judged by its basename, like `grep` and `cat`;
- `find <dir> ... -exec <reader> {} +` (also `-execdir`, `-ok`, `-okdir`), where the reader is `cat`, `head`, `grep` or another file reader or searcher. It now reads the trees under the starting points named before the expression.

A bare `find`, `find` with any other action (`-print`, `-exec ls`, `-exec echo`), and `find` naming no starting point are still not judged by the re-check. The re-check still never denies a command the full evaluation allows.
