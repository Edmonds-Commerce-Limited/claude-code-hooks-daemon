# Callout: A pipe of reading commands may stand beside a note

**Plan**: 00672

**Audience**: everyone

**A command that writes a note and then reads it through a pipe, such as `grep x notes.md | cut -c1-90`, is judged as harmless (issue #1107).** Each command of the pipe is judged by itself, and every one has to be known to run no file; `cut` and `tr` are now among them. This holds for a note a Python program writes and for one `echo` writes. A line such as `set -euo pipefail` may stand in front.

A pipe into a shell, an interpreter, `xargs`, `tee` or any command that is not known is judged as before. So is a pipe whose result goes into another file.
