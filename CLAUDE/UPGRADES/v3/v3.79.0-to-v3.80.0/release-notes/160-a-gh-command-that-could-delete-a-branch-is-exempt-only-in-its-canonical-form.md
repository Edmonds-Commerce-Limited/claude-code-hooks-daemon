# Callout: a gh command that could delete a branch is exempt only in its canonical form

**Plan**: 00665
**Audience**: operators

A `gh` command that could delete a branch or ref (`gh pr close|merge ... --delete-branch`, or `gh api` with a DELETE method or a `git/refs` path) is now judged by exact shape instead of by reading each spelling. It is exempt from the refusal, and goes on to the merged proof, only in one of two canonical forms:

- `gh pr close|merge <number|branch> --delete-branch -R <owner>/<name>`, optionally with `--merge`, `--squash` or `--rebase`, `--match-head-commit <sha>`, `--body`/`-b` and `--subject`/`-t` on a merge.
- `gh api -X DELETE repos/<owner>/<name>/git/refs/heads/<branch>`.

The repository must be named explicitly and be the judged remote's `owner/name`, on github.com. The command must carry no environment assignment, no wrapper before `gh`, no directory change, `source`, `eval`, subshell or substitution, and no URL selector or `--hostname`. Any other form that could delete a ref is refused with the cause and the canonical command filled in for the judged remote. `gh pr create -d` (draft) and other `gh` commands are not affected. `-d` is no longer accepted in place of `--delete-branch`, and a pull request must be named by number or branch.
