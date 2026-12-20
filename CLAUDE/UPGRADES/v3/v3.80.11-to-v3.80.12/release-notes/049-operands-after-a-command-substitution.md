# Callout: the operands after a command substitution are judged like any other

**Plan**: none (GitHub #982)
**Audience**: operators

`write_protected_paths` read `rm $(echo x) kit/<protected>` as `rm` with no operands and allowed it, because the command was cut at the substitution and the words after it became a separate command whose first word was never judged as a file. The guard now judges two views of a command that holds a `$(...)` or backtick pair, and refuses it if either view refuses: the command split as written (what was always judged), and a second view in which each closed substitution is one opaque word and its body is read as commands of their own. `rm $(echo x) kit/<protected>` and `make clean $(echo x) kit/<protected>` are refused; `rm $(echo x) other/file` is still allowed.

Because the second view only adds to the first, a command refused before is still refused. That includes `git show $(echo HEAD) -- kit/<protected>` and `git diff $(git merge-base HEAD main) -- kit/<protected>`, which are read-only but are still refused as they were; this change does not fix those false positives.

Limits: only closed `$(...)` and backtick pairs are lifted. A substitution with no end, `$((...))` arithmetic, and process substitutions `<(...)` and `>(...)` are read exactly as before. Nesting deeper than 32 levels, or more than 256 substitutions in one command, is judged by the first view alone, as before.
