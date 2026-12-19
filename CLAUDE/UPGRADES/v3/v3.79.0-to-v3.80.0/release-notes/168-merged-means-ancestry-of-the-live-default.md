# Callout: merged means an ancestor of the live default tip, and nothing else

**Plan**: 00665
**Audience**: everyone

A branch is merged only when its tip is an ancestor of the default branch's live tip on the remote. Each run (a
command, a hook check, a hygiene pass) reads that tip from the remote once and reuses it; when the remote cannot be
read, nothing is proven merged and every branch is kept. A clone's cached remote-tracking ref is never the proof.

A branch whose change reached the default some other way is open work, not merged: a squash or rebase copy, a
patch-equivalent commit, a park-carried branch (a park marker over work the default already holds, so only the
empty marker commit is ahead), or content that happens to be present on the default. It counts toward `branches.wip.cap`,
and no cleanup route deletes it on a merged, patch or content proof. Merge it into the default, or retire it through
the no-value verdict (`branch-reject request <name>`) or a human's approval. Which live refs may hold a branch for a
delete is set out in the shared delete decision callout (161).
