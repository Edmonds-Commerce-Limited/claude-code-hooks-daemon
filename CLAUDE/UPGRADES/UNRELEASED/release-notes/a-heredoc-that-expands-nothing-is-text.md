# Callout: an unquoted heredoc that expands nothing is judged as its quoted form

**Plan**: 00672
**Audience**: everyone

**A file pattern in an unquoted heredoc that expands nothing is no longer refused as a mention of a protected file** (issue #842). `cat > script <<EOF` with a `case` pattern such as `--option=*)` in its text is now judged as the same command with `<<'EOF'`.

**Still judged as before:** a heredoc whose text holds a `$name`, `${name}`, `$(command)` or backtick expansion that is not escaped, or a line joined with a backslash; and any heredoc given to a program that runs it, such as `bash <<EOF`. For text with patterns, quote the delimiter.

**Known limit, as with the quoted form before:** a pattern in a script that the command writes and then runs (`cat > run.sh <<EOF`, then `bash run.sh`) is not matched against the files. A protected name written out is.
