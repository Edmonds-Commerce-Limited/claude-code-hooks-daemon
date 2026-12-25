# Callout: a git query over a loop variable is no write

**Plan**: 00665
**Audience**: projects that configure `write_protected_paths`

**`for b in $(git branch -r); do git cherry main "$b"; done` is no longer refused** as a write to a protected path (issue #1026). The guard cannot place a loop variable filled by a command. It refused any git command given one, unless it knew that the command only reads.

It now knows `cherry`, `merge-base`, `rev-list`, `for-each-ref`, `show-ref`, `describe`, `name-rev`, `ls-remote`, `branch`, `diff-index` and `diff-files` as well. A git command that can change a file, such as `checkout`, `restore`, `apply` or `rm`, is judged as before, and so is a redirect to a protected path.
