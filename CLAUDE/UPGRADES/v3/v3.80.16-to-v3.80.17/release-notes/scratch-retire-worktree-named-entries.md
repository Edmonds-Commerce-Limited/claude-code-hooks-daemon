# Callout: scratch retire --worktree removes plain content only when you name it

**Plan**: none (GitHub #1091)
**Audience**: operators

Plain content in a worktree's scratch is kept unless the caller names the entry; a named entry that is uncertain and all plain is removed like the session route removes the caller's named plain entries; naming never overrides referenced, live, protected, stuck, non-plain, pinned, masked (credentials-looking) or keep-marked entries.

`bin/hooks-daemon scratch retire --worktree <path> [entry ...]` takes top-level names or `<session>/<entry>`. Naming is the caller's value call: it overrides "covered by no proof" and nothing else. The five-minute age rule applies (`--now` waives it), `--dry-run` says `would retire` with the path count and the newest change time, and each removal writes one event line that says it was named by the caller. Removal is final: there is no archive.

For many worktrees at once, `bin/hooks-daemon scratch retire --worktree-manifest <file>` applies the same named-entry route to each line of a manifest: an absolute `<worktree path>` (a relative one is refused, because it would resolve against wherever the command runs), a tab, then the entries separated by tabs (`#` comments and blank lines are ignored; a line split by spaces is refused, never guessed). Each worktree is judged on its own, one result table lists every (worktree, entry) as removed or kept with its reason, and the exit is 0 only when every named entry was removed (`--dry-run` and `--now` apply to the whole manifest). A worktree named twice is judged once. The run's time budget is checked between worktrees. If it ends first, the remaining worktrees are marked "not judged: budget" and their lines are written to a new `<file>.remaining` to re-run; an existing `.remaining` is never overwritten, and the run names the line to re-run from instead. It cannot be combined with `--worktree` or bare entries.
