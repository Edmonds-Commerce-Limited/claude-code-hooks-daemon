# Callout: A star in a row that a `while read` loop keeps as text names no file

**Plan**: 00672

**Audience**: everyone

A bash script or command may keep a table in a quoted here-document and read it with `while read`. Adding a
row with a lone `*`, such as an arm of a `case`, was refused when a protected file lay in the
folder (GitHub #1211). Bash expands nothing in such a row, so it is now allowed when the loop uses
what it reads in quotes. A row that names a protected file is refused as before. So is a row with a
star when the loop uses it without quotes, or gives it to `eval`, `bash -c` or `xargs`. An edit that
changes the loop in this way is refused too. Nothing to do.
