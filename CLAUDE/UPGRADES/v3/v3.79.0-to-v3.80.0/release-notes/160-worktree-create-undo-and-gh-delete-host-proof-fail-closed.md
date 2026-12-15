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
- The host proof above decides only whether a refusal can name the branch: a typed remote branch delete, through
  `git push` or `gh`, is refused in every spelling, the plain `git push <remote> --delete <branch>` included
  (callout 164).
- The short suffix in a generated worktree name is now a truncated SHA-256. If a WorktreeCreate event for a worktree
  made before the upgrade fires again, it gets a new directory beside the old one; nothing is lost, and normal
  worktree hygiene handles the old one.
- Delete a remote branch with `hooks-daemon delete-branch --remote-only <name>`, which proves the branch against the
  live remote and holds a lease on the proven tip.
