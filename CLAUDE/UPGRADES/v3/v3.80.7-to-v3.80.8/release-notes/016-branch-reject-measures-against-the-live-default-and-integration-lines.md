# Callout: the branch removal vote measures against the fetched default and every integration line

**Plan**: none (GitHub #908)
**Audience**: operators

GitHub issues: #908, #809, #872.

`branch-reject request` used to measure a branch only against the local default branch. When the local default was behind its remote, every commit the remote had gained since was listed as the branch's own unmerged work. Work already held on a declared release integration line (`branches.integration_lines`) was listed the same way. The defender was then bound to answer keep, and a removal could not go through.

The request now fetches first (additive and bounded, like the session-start fetch). It then measures against the local default, the remote's copy of the default, and every integration line, local and remote. A commit is listed only when it is on none of them and patch-equivalent to nothing on any of them. A file is listed only when its content is reachable from none of them. A branch wholly contained in an integration line lists nothing. The branch under review is never one of its own bases: its local ref and every remote copy of it are left out, so a branch that is itself an integration line still lists its own work, and a citation only the branch itself holds clears nothing. The defender and decider prompts name each ref with its SHA, and say when the fetch failed and the refs are as last fetched.

`delete-branch` never fetches. It checks a verdict against the same refs, as they stand.
