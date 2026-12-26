# Callout: text picked by a line filter and piped into a shell is judged

**Plan**: 00672

**Audience**: everyone

The guard for protected files now follows a written text through `grep`, `egrep`, `fgrep`, `head`, `tail`, `sort`, `uniq` and `tac` into a shell, as it already did through `cat` and `tee`, and refuses it when it names a protected file. A filter that hands on parts of lines, such as `cut`, `tr`, `grep -o` or `head -c`, still gives the note that the command could not be judged fully.
