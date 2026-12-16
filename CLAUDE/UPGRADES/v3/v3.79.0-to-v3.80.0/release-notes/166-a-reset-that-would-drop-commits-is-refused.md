# Callout: a branch reset that would drop commits is refused, and the daemon's refs change only through its commands

**Plan**: 00665
**Audience**: operators

`destructive_git` refuses a typed reset of an existing branch when the branch's old tip is not contained in the new
one, because the commits only the old tip held would survive in a reflog alone. The refused shapes are `git branch -f`,
`git branch -M`/`-C` onto an existing name, `git checkout -B`, `git switch -C`, `git worktree add -B`,
`git update-ref` of a branch or of an attached `HEAD`, `git symbolic-ref`, a forced fetch into an existing local branch
(a `+<src>:refs/heads/<name>` refspec, or `-f`/`--force`) and a `git reset` of a branch. Creating a branch that does
not exist yet and a fast-forward are allowed; a shape whose old or new tip cannot be read is refused (fail closed). The
refusal suggests a fast-forward, a new branch name for the new work, or `hooks-daemon delete-branch <name>` to retire
the branch.

A typed `git update-ref` that deletes or overwrites a ref under `refs/hooks-daemon/` (where the active-wip ledger
lives) is refused as well and pointed at `hooks-daemon active-wip`, which fetches, leases and pushes the ledger.
Reading those refs stays allowed.
