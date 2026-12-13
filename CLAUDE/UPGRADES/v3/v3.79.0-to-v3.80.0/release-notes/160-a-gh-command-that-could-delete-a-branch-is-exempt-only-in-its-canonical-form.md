# Callout: a gh command that could delete a branch is exempt only in its canonical form

**Plan**: 00665
**Audience**: operators

A `gh` command that could delete a branch or ref (`gh pr close|merge ... --delete-branch`, or `gh api` with a DELETE method or a `git/refs` path) is now judged by exact shape instead of by reading each spelling. It is exempt from the refusal, and goes on to the merged proof, only in one of two canonical forms:

- `gh pr close|merge <number|branch> --delete-branch -R <owner>/<name>`, optionally with `--merge`, `--squash` or `--rebase`, `--match-head-commit <sha>`, `--body`/`-b` and `--subject`/`-t` on a merge.
- `gh api -X DELETE repos/<owner>/<name>/git/refs/heads/<branch>`.

The repository must be named explicitly and be the judged remote's `owner/name`, on github.com. The command must carry no environment assignment, no wrapper before `gh`, no directory change, `source`, `eval`, subshell or substitution, and no URL selector or `--hostname`. Any other form that could delete a ref is refused with the cause and the canonical command filled in for the judged remote. A `gh api` call is judged only when it could delete or move a branch: an endpoint under `git/refs` with a DELETE or PATCH method, or a POST carrying a `force` field or `--input`; a GraphQL ref mutation; or a method, endpoint or body that cannot be read. A GET of `git/refs`, and a DELETE, PATCH or POST on an endpoint that is clearly not `git/refs` (a label, a comment, a release), are not affected. A PATCH of a ref is always refused, naming `git push` as the guarded route. `gh pr create -d` (draft) and other `gh` commands are not affected. `-d` is no longer accepted in place of `--delete-branch`, and a pull request must be named by number or branch.
