# Callout: a gh command that could delete a branch is exempt only in its canonical form

**Plan**: 00665
**Audience**: operators

A `gh` command that could delete or move a branch is judged as a whole command, by exact shape, instead of by where the `gh` word stands in it. The judgement applies when the command text holds a `gh` token (a bare word, or a path ending `/gh`) and any one of these trigger tokens: `-d` (alone or inside a short-flag cluster), `--delete-branch` in any spelling, `DELETE`, `PATCH`, `graphql`, `git/refs`, `/branches/`, `rename`, `repo delete`, `repo sync`, `alias`, `--input`, `xargs`, or a `POST` method flag. Quoted or escaped spellings are read as the words they make. A `gh` subcommand that is not a built-in is read as an alias from `gh`'s config (`$GH_CONFIG_DIR/config.yml`, else `~/.config/gh/config.yml`), and a `gh api` call whose method or endpoint holds a shell expansion counts too.

A command that holds such a `gh` token and trigger token is refused unless the whole command, stripped of surrounding whitespace, is exactly one simple `gh` command in one of two canonical forms: no list, pipe, background marker, newline, subshell, substitution, redirection, here-string, environment assignment or wrapper anywhere in it.

- `gh pr close|merge <number|branch> --delete-branch -R <host>/<owner>/<name>`, optionally with `--merge`, `--squash` or `--rebase`, `--match-head-commit <sha>`, `--body`/`-b` and `--subject`/`-t` on a merge.
- `gh api --hostname <host> -X DELETE repos/<owner>/<name>/git/refs/heads/<branch>`.

The host must be written out, and must be the judged remote's host (an ssh alias resolved), because `gh` reads the host of a bare `-R <owner>/<name>` from `GH_HOST` in an environment this check cannot see. The repository must be the judged remote's `owner/name`. A pull request is named by number or branch, never by URL, and `-d` is not accepted in place of `--delete-branch`. The refusal names the cause and prints the canonical commands filled in for the judged remote.

Other results of the whole-command rule:

- A `gh pr create -d` (draft) that carries no other trigger token, a GraphQL request whose document was read and holds no ref mutation, `gh pr list`, `gh pr view`, and a `gh pr merge` without a delete flag are not affected.
- Any other command that holds a `gh` token and a trigger token is refused, including some that are harmless: an `echo` or a commit message that mentions `gh` and `-d`, a `gh api` GET of `git/refs`, a `DELETE` of a label or release, and any `gh repo sync`. This over-refusal is accepted so that no spelling or position of `gh` is missed.
- A PATCH of a ref, a GraphQL `updateRef`/`updateRefs`, and `gh repo sync --force` have no canonical form and are always refused, naming `git push` (and for the sync, `git merge`) as the guarded route.
- A `gh` shell alias is always refused; a non built-in subcommand with no readable alias config is allowed only when nothing in the command carries a trigger token.
- A remote with more than one `remote.<name>.url`, or a push URL that differs from its URL, names no single repository, so it is refused when the proof needs it.
