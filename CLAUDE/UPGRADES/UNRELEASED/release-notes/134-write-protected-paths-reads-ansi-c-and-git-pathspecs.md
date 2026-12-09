# Callout: write_protected_paths reads ANSI-C quoted names and git pathspecs

**Plan**: 00474
**Audience**: everyone

`write_protected_paths` now denies three write shapes it used to let through. An ANSI-C quoted word (`$'.env.x\x2elocal'`) is decoded to the name it spells before it is judged, and an escape that cannot be decoded is read as any text, so it is denied when it could name a listed path. A `git` pathspec is judged the way git reads it: a quoted wildcard still selects files (`git checkout HEAD -- '*.local'`), a `*` matches a leading dot, and a pathspec that opens with a wildcard is also tried below the top of the repository. A magic prefix (`:(glob)`, `:(top)`, `:/`, `:!`) is dropped before the name is judged, and `--pathspec-from-file`, whose list cannot be read, is denied whenever any path is listed. Addresses issue 533.
