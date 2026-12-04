# Callout: a jq expression with `//` in a quoted argument is no longer denied as an unreadable glob

**Plan**: none (Ledger 00474 N837)
**Audience**: operators

- **What was wrong.** A read-only command carrying a jq alternative operator inside a quoted `+(...)` group, such as `gh pr view N --json state,mergedAt --jq '.state+" "+(.mergedAt//"")'`, was denied by the secret file guard (R-SECRET-BASH-MENTION, "where this command's paths lead could not be worked out"). The guard rescans a quoted body for extglob words because `bash -c` may run it, and the `/` of `//` split that word so its group never closed. The guard could not read the pattern and failed closed.
- **What changed.** A group that does not close is now read as any name, the widest reading, and the word is judged against the protected globs like any other: allowed when it cannot reach a protected path, denied when it can. Quoted bodies are still rescanned, and a word whose directory cannot be listed or whose stat fails still fails closed.
- **Cost.** An unclosed group in a word that sits under a directory holding a protected file is now judged by what it could match there, so such a word is denied by its match instead of by the unreadable-pattern refusal. No setting changes.
