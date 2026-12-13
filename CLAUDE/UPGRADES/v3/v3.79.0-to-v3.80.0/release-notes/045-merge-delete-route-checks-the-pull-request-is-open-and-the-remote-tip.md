# Callout: the merged-PR delete route checks the pull request and the remote tip

**Plan**: 00665
**Audience**: operators

The `gh pr merge --delete-branch` route is exempt from the merged proof only when the pull request is open and its head commit is the remote branch's live tip. For any other state, a tip that differs, or a state that cannot be read, the branch goes through the ordinary remote proof. A `gh api` delete with `GH_REPO` or `GH_HOST` set in front is refused, as the `gh pr` route already did.
