# Callout: a multiplication is no file pattern

**Plan**: 00672
**Audience**: everyone with `secret_file_guard` enabled

**`secret_file_guard` does not read a `*` or `?` in shell arithmetic as a file pattern** (issue #1132). `echo $((2 * 3))` was refused in a project with a protected file in the working directory, and so was a script holding such a line.

It covers `$(( ))` in every shell, and `(( ))` and `for (( ))` where bash reads the text. A command substitution inside the arithmetic is still judged, and so are `((cat *) )`, which is a subshell, and `(( ))` where another shell may read it.
