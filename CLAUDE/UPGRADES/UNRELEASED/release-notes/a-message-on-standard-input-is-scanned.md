# Callout: A commit message on standard input is scanned

**Plan**: 00672

**Audience**: everyone

**`sensitive_content` now also reads a message that a file hands to the command on its standard input (issue #1176).** That is `git commit -F - < m.txt` and `cat m.txt | git commit -F -`, and the short option with the name against it, `git commit -Fm.txt`. Before, a blocked term in such a file went through without a word. The same holds for `git tag`, for a `gh` body, and for a commit made with `git commit-tree`.

**Not covered:** a message that another program makes, such as `sort m.txt | git commit -F -`. Its text is not known before the command runs.
