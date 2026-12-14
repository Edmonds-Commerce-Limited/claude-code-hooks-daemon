# Callout: the worktree-create branch undo and the gh delete-route host proof now fail closed

**Plan**: 00665
**Audience**: operators

- WorktreeCreate: when `git worktree add` fails, the undo no longer removes a branch on a guess. The check for a
  branch of the same name now has three outcomes (present, absent, unknown) and unknown is treated as present. A
  branch is removed only when this run created it and it still points at the commit the run started it at; the
  removal is a conditional ref delete, never a force delete. In any doubt the branch is kept and a log line says so.
- The `gh` delete-route guard no longer reads an ssh host name as GitHub from its spelling alone. For an ssh remote
  the host is resolved with `ssh -G`, and the proof holds only when that host is the one the `gh` command names.
  A remote is refused as not judgeable when `core.sshCommand` is set, when `GIT_SSH_COMMAND` or `GIT_SSH` is in the
  environment, or when `ssh` is missing, times out or gives an answer that cannot be read. HTTPS remotes are judged
  as before. A `file://` URL is no longer accepted as a hosted remote for the proof.
- The `ssh -G` host proof is asked with the user and port the remote URL names, as git's ssh gets them, so a
  `Match user` block in the ssh config is judged as it applies to the connection git makes.
- A remote branch delete through `git push` is allowed only as exactly one plain `git push <remote> --delete <branch>`
  command (or `-d`, or the `:<branch>` form): a git option before `push`, an environment assignment, a wrapper, a
  chain, a pipe or a redirect makes it refused, and the refusal prints the canonical form.
- If a delete command that used to be accepted is now refused as unjudgeable, use the canonical `gh` form against an
  HTTPS remote, or remove the ssh override.
