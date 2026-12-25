# Callout: a star in a note that a Python program writes is text

**Plan**: 00672
**Audience**: everyone

**A `python3 -c` program that writes Markdown may hold a star that stands alone** (issue #1107). `its ** bold` was refused as a file pattern, and the refusal named the star.

It counts as text when the program is the whole command, behind at most one `cd`, and every file it can write to is named in it and is a note: `.md`, `.txt`, `.rst`, `.log` or `.csv`. A program that can write another file, or that stands beside another command, is judged as before.
