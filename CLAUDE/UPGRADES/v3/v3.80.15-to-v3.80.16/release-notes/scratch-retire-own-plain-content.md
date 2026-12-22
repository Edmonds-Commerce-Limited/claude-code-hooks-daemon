# Callout: scratch retire removes your own plain scratch content

**Plan**: none (GitHub #1050)
**Audience**: operators

`hooks-daemon scratch retire <entry>` now removes an entry of the calling session's own scratch directory even when no no-value proof covers it, as long as the entry is plain content: regular files, links and directories only, no repository of any shape (a `.git` directory or file, a bare git directory), no special file and one filesystem. It deletes only the paths it judged, re-checking each just before it goes and never following a link, so anything that appeared or changed in the meantime stays and the line says `retired partially`; content changed in the last five minutes is refused unless `--now` is given. The removal is final, with no archive, and it is written to the disposal events as `retire-own-plain` with counts and a digest, never content. The scope is deliberately narrow: only the caller's own session, and plain scratch of other or finished sessions is still held by the TTL sweep (a follow-up issue covers it); a refused entry now says why it is not plain and that a human removes it.
