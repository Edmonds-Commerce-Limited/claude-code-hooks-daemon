# Callout: an apostrophe in a printed text does not make its words file names

**Plan**: 00672

**Audience**: everyone who protects files with `secret_file_guard`

No longer refused: a text with an apostrophe spelled `'It'\''s done: rows.go is read.'` that is
only printed or written to a note, when a word of it looks like a protected name and no such file
is there. It is now judged like the same text without the apostrophe (#1216). Nothing to do.

Still refused, with or without an apostrophe: a protected word that has no ending such as `.go`.
