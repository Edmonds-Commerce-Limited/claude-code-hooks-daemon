# Callout: a product before a bracket is no file pattern

**Plan**: 00672
**Audience**: everyone

**`python3 -c "print(100*(d[1]))"` is no longer refused in a project that holds a protected file** (issue #842). The secret guard read `*(` as the start of one of bash's extended patterns, although the program stood in quotes.

It holds for a quoted `python -c` program that parses, also inside a command substitution. A program with such a group in a string or a comment is judged as before, and so is one that uses a file pattern of its own, and every file name in the program.
