# Callout: A commit message file is read wherever the command names it

**Plan**: 00672

**Audience**: everyone

**`sensitive_content` now reads a message file in the folder the commit runs in, and also one that reaches the command on its standard input (issue #1176).** Before, a blocked term in such a file went through without a word. New are:

- a move before the commit: `cd <worktree> && git commit -F m.txt`, and `git -C <worktree> commit -F m.txt`. The file was looked up in the folder the command started in;
- standard input: `git commit -F - < m.txt` and `cat m.txt | git commit -F -`;
- the short option without a space or beside others: `git commit -Fm.txt`, `git commit -qF m.txt`.

The same holds for `git tag`, for a `gh` body, and for a commit made with `git commit-tree`. `github_auto_close_keywords` finds a message file after a move, too.

**Not covered:** a message that another program makes, such as `sort m.txt | git commit -F -`. Its text is not known before the command runs.
