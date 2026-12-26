# Callout: More ways to edit a note with a Python command are allowed

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` leaves the text alone that a `python3 -c` or here-document program writes into a Markdown or text file. It now does so too when that text holds a word that is also a command, such as "at", "script" or "watch", or a star or `!` directly before a bracket (`**name**(b)`), when the program prints to `sys.stderr`, and when the command:

- has a comment line, or a line such as `F=docs/n.md`, before the program;
- calls `/usr/bin/python3`, or gives Python `-O`, `-P` or `-b`;
- searches for a pattern with a `>` in it afterwards, or throws output away with `2>/dev/null`;
- names a file with a plus sign.

A command that may run the note, and a program that writes a script, are judged as before. Nothing to do.
