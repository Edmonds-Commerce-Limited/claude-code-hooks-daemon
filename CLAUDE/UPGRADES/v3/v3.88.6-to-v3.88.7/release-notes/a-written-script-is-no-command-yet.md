# Callout: writing a script is not running it

**Plan**: 00672

**Audience**: everyone whose agents write scripts from a heredoc

The text of a quoted heredoc that is written to a file, or read by another language, is no longer
refused as a long-running command when another command stands behind it (GitHub #1224). Where the
same call may also run a file as shell text, the written text is judged as before.

An awk program in such a text is no longer taken for a file name pattern when it cannot print its
own text (GitHub #1125). A real pattern beside it is refused as before.

The tests hold both sides: what is allowed now, and what stays refused. Nothing to do.
