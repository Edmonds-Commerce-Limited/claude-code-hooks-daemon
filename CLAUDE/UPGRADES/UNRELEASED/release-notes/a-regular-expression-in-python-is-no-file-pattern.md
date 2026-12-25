# Callout: a regular expression in a Python program is no longer read as a file name

**Plan**: 00672
**Audience**: everyone

**A Python program given with `python3 -c` or a quoted here-document may hold an expression such as `^[^#]*(?:a|b)`** (issue #1107). The `*(` in it is also how one of bash's extended patterns opens, so `secret_file_guard` matched the text against the files that exist and could name it as a protected file.

It counts as text when the program only reads and prints: it imports nothing but a few known modules, and runs, expands and writes nothing. Any other program, and one whose text a shell may read, is judged as before.
