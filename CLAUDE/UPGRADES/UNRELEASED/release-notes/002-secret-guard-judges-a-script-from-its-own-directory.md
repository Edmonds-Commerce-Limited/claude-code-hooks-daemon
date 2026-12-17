# Callout: a new script that starts by changing to its own directory is judged, not refused

**Plan**: none (GitHub #739)
**Audience**: operators

For every project whose scripts open with `cd "$(dirname "${BASH_SOURCE[0]}")"` (or the `$0` spelling, or `script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"`): the secret guard no longer refuses to let such a script be written, or writes it only with a not-fully-judged warning.

The guard now reads `dirname "${BASH_SOURCE[0]}"`, and in a script that starts with a shebang line `dirname "$0"`, as the directory of the file being written, so the `cd` is judged like a literal one and the relative paths after it are resolved from that directory. A `$(cd DIR && pwd)` lookup runs in a subshell and does not move the script; when DIR is an absolute, plainly spelled path (the script's own directory is one) or a lone variable, it is read as DIR itself, so that directory's name is still judged. Any other lookup is judged as before. A relative path that reaches a protected file is still denied. A `cd` to a directory only known at run time is judged as before. Makefiles, scripts holding a heredoc, a shell `-c` program, `su -c`, `ssh` or `eval` (where `$0` names something else), and text added by an Edit rather than a whole-file Write are read as written (GitHub #739).

Not covered yet: a Bash command that only quotes the bootstrap line, in a message or a quoted heredoc body, can still be judged as if it ran (GitHub #739, second comment).
