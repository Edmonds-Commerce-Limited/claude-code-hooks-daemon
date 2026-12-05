# Callout: a script holding `tar -C "${R}" ...` is no longer denied whole by the secret guard

**Plan**: 00474
**Audience**: operators

- **What was wrong.** In a project whose link scan could not finish (a large tree), a `Write` of a script that moved to a directory computed when it runs, such as `tar -cf - -C "${R}" evidence`, was denied by `secret_file_guard` (R-SECRET-SCRIPT-AUTHOR) although the script named no protected path. Every relative word in the file, even the `#!` line, counted as unplaceable.
- **What changed.** The script-authoring route now allows such a file with an advisory naming the first word it could not follow and its line and column. A protected name, a literal `tar -C DIR` or `cd DIR` that leads to a protected file, and any link the finished part of the scan placed still deny. A finished link scan still judges the words after a computed move. The Bash route is unchanged: the same `tar` line typed as a command, which runs now, is still denied when the scan did not finish.
- **Action.** None needed.
