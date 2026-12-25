# Callout: a search pattern may hold an escaped bar

**Plan**: 00672
**Audience**: everyone with `destructive_git` or `git_stash` enabled

**A `git grep` or `git log` search for the name of a guarded command is allowed when its double-quoted pattern holds `\|`, `\.` or `\b`** (issue #757). Such a search was refused as if it ran the command it looks for; the same pattern in single quotes already passed.

Bash keeps such a backslash as written, so the pattern is text. A pattern with a substitution, a variable or an escaped quote is judged as before, and so is the command line given to `git submodule foreach` or `git rebase --exec`.
