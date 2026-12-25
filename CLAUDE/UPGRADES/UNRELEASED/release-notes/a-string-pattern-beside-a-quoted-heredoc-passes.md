# Callout: a string pattern beside a quoted heredoc is no longer refused

**Plan**: 00672
**Audience**: everyone who writes shell scripts and tests with an agent

**`secret_file_guard` no longer refuses a script for a star that no shell expands twice over** (issue #842). A `case` arm (`*)`) or a `[[ "$x" == *y* ]]` test passed on its own, and so did a stub written with `cat > file <<'EOF'` that holds a star. A script with both was refused, although neither star names a file.

A star that some shell does expand is refused as before: outside the heredoc, in a heredoc that `bash` runs, and in a substitution inside an unquoted heredoc.
