# Callout: deleting a remote branch through GitHub meets the same merged proof as `git push --delete`

**Plan**: 00665
**Audience**: everyone

The merged proof that guards `git push --delete <name>` now guards every other way a command removes a branch from the remote through GitHub: `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>` (in any spelling of the method, the endpoint or the full URL), and `gh pr close <n> --delete-branch` / `gh pr merge <n> --delete-branch` (also `-d`).

The branch is judged by the same proof: merged into the remote default branch or a declared integration line, confirmed against the live remote. A merged branch is deleted with no further step. A branch that is not merged is refused, and the refusal names the two routes open for it: the no-value verdict (`branch-reject request <name> --remote-only`) and a human's approval.

For a pull request, the branch is the pull request's head, read with `gh pr view <n> --json headRefName,headRepositoryOwner`. A head that cannot be read, or that lives in another repository than the remote being judged, is refused. A tag, the default branch and an exempt or protected name are always refused.

`gh pr merge <n> --delete-branch` merges first, so the head is merged by the time it is deleted. It is allowed when the pull request lands on the default branch or a declared integration line; a merge into any other base is judged by the merged proof like the rest.

The repository named by `gh api` or `-R/--repo` is matched to the configured remote whose URL names it; a repository no remote names is refused.
