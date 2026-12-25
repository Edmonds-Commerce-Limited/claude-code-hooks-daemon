# Callout: A message may quote a refused git command

**Plan**: 00672

**Audience**: everyone

**A teamchat message, and the reason given to `branch-reject`, `branch-park` or `branch-keep`, may now quote a git command the guard refuses (issue #830).** The guard read the words of the text as a command, so a report about a refusal was refused itself. The text is free only when the whole command does nothing but hand it over: a `$( )` that runs something, a second command, or text piped to a shell is judged as before.
