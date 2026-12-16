# Callout: deleting a remote branch through GitHub is refused, and pointed at the leased command

**Plan**: 00665
**Audience**: everyone

A typed `gh` command that removes a branch from the remote is refused, as a typed `git push --delete` is (callout
164): `gh api` with a DELETE on `git/refs` (such as `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>`, in
any spelling of the method, the endpoint or the full URL) and `gh pr close <n> --delete-branch` /
`gh pr merge <n> --delete-branch` (also `-d`). A merged branch is refused too. The refusal prints
`hooks-daemon delete-branch --remote-only <name>`, which proves the branch by ancestry against the live remote, holds a
lease on the proven tip and deletes only that tip.

For a pull request, the refusal names the pull request's head branch, read with
`gh pr view <n> --json headRefName,headRepositoryOwner`; when the head cannot be read, or lives in another repository
than the remote being judged, it prints `<name>` instead. To land a pull request, merge it without a delete flag, then
run the leased command for its branch. A squash or rebase merge does not merge the branch by ancestry, so the branch is
open work and is kept (callout 168).

A branch the leased command refuses has two routes: the no-value verdict (`branch-reject request <name> --remote-only`)
and a human's approval (callout 016). A tag, the default branch and an exempt or protected name are always refused.
