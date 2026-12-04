# Callout: a jq expression with `//` in a quoted argument is no longer denied as an unreadable glob

**Plan**: none (Ledger 00474 N837)
**Audience**: operators

- **What was wrong.** A read-only command carrying a jq alternative operator inside a quoted `+(...)` group, such as `gh pr view N --json state,mergedAt --jq '.state+" "+(.mergedAt//"")'`, was denied by the secret file guard (R-SECRET-BASH-MENTION, "where this command's paths lead could not be worked out"). The guard rescans a quoted body for extglob words because `bash -c` may run it, and it split that word at the `/` of `//`, so the group never closed and the guard failed closed.
- **What changed.** The guard now reads a word the way bash does. A `/` inside an extglob group does not split the word: the group is one path component. A name never holds a `/`, so each option of a group that contains one can match nothing and is dropped; the remaining options are compiled as before. A group left with no option matches nothing (the jq case, now allowed), so `@(/|*)` and `@(/|.*)` still match every name or every dotfile and are denied when a protected file is there. A paren that is escaped, quoted or inside a bracket is literal and does not close the group, and a group holding an escape or quote is read as any name rather than skipped. A group that never closes anywhere in a glob word is a bash syntax error and is still denied. Quoted bodies are still rescanned, and a word whose directory cannot be listed or whose stat fails still fails closed.
- **Cost.** None for allowed commands. No setting changes.
