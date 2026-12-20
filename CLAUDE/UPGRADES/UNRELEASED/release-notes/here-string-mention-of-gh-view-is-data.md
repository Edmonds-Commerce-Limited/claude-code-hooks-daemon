# Callout: a here-string that mentions `gh issue view` is no longer denied

**Plan**: none (GitHub #1013)
**Audience**: everyone

A message passed on a here-string, such as `teamchat reply x <<< 'see gh issue view 701 --json title'`, was denied by the `gh issue view` and `gh pr view` comment guards, because any `<<<` in a command made every quoted mention count as code. A here-string is now read as data when the command receiving it is one that only reads its input, such as `teamchat`, `cat`, `grep`, `jq`, `gh` or `git`, exactly as a quoted argument is. Any other receiver still counts as running it, for example `bash <<< 'gh issue view 7'` or `source /dev/stdin <<< '...'`, so an unusual command can still be denied. The suggested rewrite for a `--json` list now adds the body as well as the comments, as the block message asks.
