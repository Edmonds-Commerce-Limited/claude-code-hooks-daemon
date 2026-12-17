# Callout: A search command's pattern is text, not a path

**Plan**: none (GitHub #478)
**Audience**: operators

`secret_file_guard` no longer judges the pattern of a search command as if it named a file. The first operand of `grep`/`egrep`/`fgrep`/`rg` (also after `--`), the argument of `-e`/`--regexp`, and the program of an `awk` command are matched against input and never opened, so a quoted regex such as a `.*`-prefixed token is allowed in a Bash command and in a written shell script (a `grep` line whose later operands are plain `"$1"`-style variables). Everything that names a file stays judged as before: file operands, `-f`/`--file` pattern files, `rg -g`/`--glob`/`--iglob`/`--files`, `awk -f`, redirections and operands after the pattern (GitHub #478).
