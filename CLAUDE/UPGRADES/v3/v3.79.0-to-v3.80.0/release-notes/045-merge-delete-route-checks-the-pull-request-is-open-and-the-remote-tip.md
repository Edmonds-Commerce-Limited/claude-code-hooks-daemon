# Callout: a pull request's merge-and-delete has no exemption

**Plan**: 00665
**Audience**: operators

`gh pr merge --delete-branch` is refused whatever the pull request's state, even when it is open and its head commit is
the remote branch's live tip: like every typed remote delete (callout 164), the refusal prints
`hooks-daemon delete-branch --remote-only <name>`. Merge the pull request without a delete flag, then run the leased
command. A `gh api` delete with `GH_REPO` or `GH_HOST` set in front is refused, as the `gh pr` route is.
