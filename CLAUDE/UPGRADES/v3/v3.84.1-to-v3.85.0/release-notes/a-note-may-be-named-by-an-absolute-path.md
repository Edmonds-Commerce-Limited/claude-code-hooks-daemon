# Callout: A note may be named by an absolute path

**Plan**: 00672

**Audience**: everyone

**Text with a star in it may be written to a note by the note's absolute path (issue #842).** `printf '%s\n' 'a .*b' > /srv/app/case.txt` is allowed like the same command with a relative path. The same holds for a note that a Python program writes (issue #1107), and for one that a teamchat message is read from.

What counts as a note has not changed: a file with the ending `.txt`, `.md`, `.rst`, `.log` or `.csv`, in a command that runs no file.
