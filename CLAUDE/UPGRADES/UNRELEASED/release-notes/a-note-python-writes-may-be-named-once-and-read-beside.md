# Callout: a Python program may name its note in a variable, and a reader may stand beside it

**Plan**: 00672
**Audience**: everyone

**A Python program that writes Markdown with a star in it is allowed in two more common forms** (issue #1107). The note's name may stand in a variable, as in `p = 'notes.md'` and then `open(p, 'w')`, when the program sets that variable once, by a statement of its own, to the literal name. And a command that runs no file, such as `grep`, `wc` or `tail`, may stand before or after the program.

A variable that is set twice, or inside a block, is judged as before. So is a program beside a command that could run the note, or beside any redirection.
