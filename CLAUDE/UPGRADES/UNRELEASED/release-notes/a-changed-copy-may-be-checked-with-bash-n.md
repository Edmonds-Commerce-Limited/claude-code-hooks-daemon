# Callout: a script may check a changed copy of itself with `bash -n` beside rows with a file pattern

**Plan**: 00672

**Audience**: everyone who writes shell scripts that keep a table in a here-document

A row with a file pattern, such as `*.txt` or a lone `*`, in a quoted here-document names no
file when a `while read` loop only keeps the row as text (GitHub #1211). When the loop
wrote a value from the row to a file and gave that file to `bash -n`, the row was still
refused, as if the file were run. `bash -n` only checks the syntax, so such a row is now
allowed. A script that runs the file, sources it or turns the option off again with `+n` is
refused as before.

A file given to a shell behind an option that takes a word, such as `bash -o pipefail`, now
counts as run too. Nothing to do.
