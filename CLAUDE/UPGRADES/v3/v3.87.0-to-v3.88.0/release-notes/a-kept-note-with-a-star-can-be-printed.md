# Callout: A note kept in a variable may hold a star

**Plan**: 00672

**Audience**: everyone

`x=$(cat <<'EOF' … EOF)` followed by `echo "$x"` was refused by `secret_file_guard` when the text held a lone star, such as a bullet list or `a * b`. The text is now read as the quoted value it is, so what the command does with `$x` decides: printing it, counting it with `wc`, or giving it to `git commit -m` or `gh issue comment --body` opens nothing. The same holds for a text assigned directly, `x="* one item"`. A text that a shell runs, or a `$x` without quotes, is judged as before. Nothing to do.
