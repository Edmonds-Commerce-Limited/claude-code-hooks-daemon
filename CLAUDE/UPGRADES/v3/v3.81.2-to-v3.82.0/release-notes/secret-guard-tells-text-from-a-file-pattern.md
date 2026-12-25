# Callout: the secret guard no longer takes ordinary text for a file pattern

**Plan**: 00672
**Audience**: everyone

**A script edit or a command is no longer refused because a `*` or a `[` in its text could match a protected file beside it** (issue #842). It happened only in a folder that holds a protected file or a link to one, so the same edit passed elsewhere. These are read as text now:

- **A pattern bash matches against a string**: an item of a `case` (`*) echo no;;`) and the words inside `[[ ... ]]`.
- **A quoted value that is only printed or compared**: `greeting="* OK ready"`, `pat='.*\n'`.
- **A regular expression with alternatives in an `awk` program**: `awk '/x(15|16)\*\*/' notes.md`.
- **Python source given by `-c` or by a heredoc with a quoted delimiter**, when no shell can read it. The strings in it stay judged if the program expands patterns, starts commands or writes files.

**Not covered yet**, so still refused in such a folder: a git pathspec such as `':(glob)*'`, a `case` in a script written by a heredoc with an unquoted delimiter or by `printf`, and some regular expressions given to Python's `re.sub`.

A pattern bash does expand is judged as before, also right beside such text: `cat *`, `x='*'; cat $x`, `case "$1" in *) cat *;; esac`.
