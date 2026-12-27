# Callout: a word of a printed text or a note is not read as a file name

**Plan**: 00672

**Audience**: everyone who protects files with `secret_file_guard`

No longer refused (#1216), when a word looks like a protected name such as `rows.go` and no such
file is there:

- a text with an apostrophe, spelled `'It'\''s done: rows.go is read.'`, that is printed, written
  to a note or piped to a message;
- the same word anywhere in the body of a quoted here-document that is written to a note (`.txt`,
  `.md`, `.rst`, `.log`, `.csv`), also with an apostrophe before it, first on its line or behind a
  dash, while nothing in the command can run the note;
- a text sent with `teamchat` behind a time limit (`timeout 60 teamchat say ...`) or with its
  receipt cut to a width.

Still refused, with or without an apostrophe: a protected word that has no ending such as `.go`.
Nothing to do.
