# Callout: a question mark the shell never expands is not judged as a glob

**Plan**: none (GitHub #938)
**Audience**: operators

A `.bash` script Write was refused as R-SECRET-SCRIPT-AUTHOR on a lone `?`, such as the `?` of `rc=$?` or of a `--format='%G?'` placeholder. Read from a working directory that is a link leading out of the project, any glob-shaped word was judged as possibly reaching a protected file, and the refusal named "entry 1" and pointed at the first `?` in the file.

- **Only a glob character bash expands counts.** One inside quotes (even quotes covering only part of a word), one that is escaped, and the `?` or `*` of a special parameter (`$?`, `$*`) are literal. A word whose every glob character is literal is not judged as a glob, in scripts and in Bash commands alike.
- **A real glob is still judged.** An unquoted glob that reaches a protected file is refused as before, including one beside a `$?` and one after quoted text in the same word.
- **The position leads to the judged word.** A refusal on a glob now points at the first occurrence bash would expand, not at a literal one earlier in the file. No matched characters are printed.
