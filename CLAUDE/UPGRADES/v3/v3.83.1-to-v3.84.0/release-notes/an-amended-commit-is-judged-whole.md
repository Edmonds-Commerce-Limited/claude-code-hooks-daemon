# Callout: an amended commit is judged on everything it introduces

**Plan**: 00672
**Audience**: everyone

**`git commit --amend` is now scanned for private terms and patterns against the parent of the commit it replaces** (issue #1089). Until now only what was staged on top of that commit was read, so a term the replaced commit already held went into the new one unseen. Taking the term out in the amend is allowed.

An amended merge commit is still compared with the merge itself, because against one parent it would show everything the merged branch brought. So is a commit whose parent the clone does not hold (a shallow clone). The syntax check of staged files is not changed.
