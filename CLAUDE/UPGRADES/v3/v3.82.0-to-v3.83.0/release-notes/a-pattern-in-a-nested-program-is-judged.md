# Callout: a file pattern in a `bash -c` program is judged beside its own quoted spelling

**Plan**: 00672
**Audience**: everyone

**A bare file pattern in a program given to `bash -c`, `eval` or `ssh` is now refused when it reaches a protected file, also when the same word stands quoted elsewhere in the command** (issue #1162). In `bash -c "grep 'demo.*' x; cat demo.*"` the quoted word is a search pattern and the second one is expanded, but the guard took both for text.

A command whose nested program holds the pattern only in quotes is allowed as before.
