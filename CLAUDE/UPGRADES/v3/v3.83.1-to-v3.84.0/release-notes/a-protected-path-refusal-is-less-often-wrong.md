# Callout: a report about a protected path can be sent, and `git init` is no longer refused

**Plan**: 00672
**Audience**: everyone

**A message that quotes a refused command can now be posted with a here-document** (issue #1109). `write_protected_paths` read the body of `teamchat reply … <<'EOF'` as commands, so a seat could not report the refusal it had just met. A body posted by a teamchat message verb with a quoted delimiter is now text. An unquoted delimiter, a shell as the receiver, or a pipe behind the verb keeps the body judged.

**`git init .` in the project's root is allowed** (issue #1101). It creates `.git` and leaves every other file alone, but was judged as if it wrote the whole tree.

**A refusal says when the command does not name the protected path.** Such a command is refused because one of its words, for example `.` or a wildcard, may reach the path. The text now says that instead of leaving you to look for a path you never typed.
