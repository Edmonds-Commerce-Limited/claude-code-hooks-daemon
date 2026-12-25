# Callout: an awk program inside a command substitution is text

**Plan**: 00672
**Audience**: everyone

**`n=$(awk '/^tests\/.*bash$/' log.txt)` is no longer refused by the secret guard** (issue #842). The program was read as a file pattern there, while the same command on its own passed. It holds for backticks and for a script written with `Write` too.

A program that can print text it was given stays judged as before: one with a string in it, or with `ARGV`, `PROCINFO`, `SYMTAB` or `@`. So does every file the `awk` command reads.
