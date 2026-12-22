# Callout: scratch retire is fast on a large scratch root

**Plan**: none (GitHub #1051)
**Audience**: operators

`hooks-daemon scratch retire <entry>` no longer classifies the whole scratch root to judge one entry. Only the named entries are judged in full (liveness, git state of their repositories, tracked-file references, keep marker, age). Every other entry is still walked, but only for the git pointers (`.git` files, `commondir`, `alternates`) that could lead into a named entry, so an entry another repository depends on is still refused, an unreadable pointer or an entry the walk could not finish still holds the entries that can be pointed into, and the root-wide inputs (tracked files, references, the session directory's holds) are read as before. The expensive part, a git classification of every repository in the root, is gone: a dry run on a synthetic root of about 560 entries fell from 19 s to a few seconds, and the cost now follows the size of the tree walked rather than the number of repositories. `worktree-reap` and the sweep are unchanged.
