# Callout: an unparked branch no longer shows as parked until the next session

**Plan**: none (GitHub #947)
**Audience**: operators

After `branch-park <branch> --clear` of a park that wrote no commit (the default park since #922), `branch-preflight` and the branch creation guard's deny list kept tagging the branch `[parked]` until the next session start. The pool count was already right; only the label was stale. The clear now drops the `parked` label it staged, and the next session start writes the branch's real label.
