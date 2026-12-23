# Callout: scratch retire --worktree removes plain content only when you name it

**Issue**: #1091
**Audience**: operators

Plain content in a worktree's scratch is kept unless the caller names the entry; a named entry that is uncertain and all plain is removed like the session route removes the caller's named plain entries; naming never overrides referenced, live, protected, stuck, non-plain, pinned, masked (credentials-looking) or keep-marked entries.

`bin/hooks-daemon scratch retire --worktree <path> [entry ...]` takes top-level names or `<session>/<entry>`. Naming is the caller's value call: it overrides "covered by no proof" and nothing else. The five-minute age rule applies (`--now` waives it), `--dry-run` says `would retire` with the path count and the newest change time, and each removal writes one event line that says it was named by the caller. Removal is final: there is no archive.
