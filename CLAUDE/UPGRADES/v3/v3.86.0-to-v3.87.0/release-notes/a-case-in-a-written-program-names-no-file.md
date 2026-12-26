# Callout: A `case` in a program that a script writes names no file

**Plan**: 00672

**Audience**: everyone

A script that writes a small program with a here-document was refused by `secret_file_guard` when that program held a `case` with `*)` or a `[[ … == * ]]`, and the here-document had no quotes around its end word. The program is now read as it will be written, so what it compares with is not taken for a file name. A star that the program or the script does open is judged as before. Nothing to do.
