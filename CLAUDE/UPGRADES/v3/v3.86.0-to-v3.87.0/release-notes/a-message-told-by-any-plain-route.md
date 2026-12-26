# Callout: A message that quotes a git command can be told by any plain route

**Plan**: 00672

**Audience**: everyone

A message that only quotes a git command was refused when its text sat in a variable that was printed, piped into `teamchat` or handed over as a here-string, when the verb stood in a loop or an `if`, in `teamchat work add --what '...'`, and when the address `gh issue create` prints was kept in a variable. Such text is posted, printed or noted and never run, so it is allowed now.

**Still refused:** a text that may reach a shell, also as one of several commands in a group, a loop or an `if` whose output is piped on to it. Nothing to do.
