# Callout: a deploy-key ssh command no longer blocks the remote review

**Plan**: none (GitHub #909)
**Audience**: operators

`branch-reject request --remote-only` refused on any repository whose `core.sshCommand` (or `GIT_SSH_COMMAND`, `GIT_SSH`) was set, whatever it held, because the ssh host the remote reaches could not be proven. The local request still advised `--remote-only` there, a route that could not run.

- **Plain `ssh` with options is honoured.** An override such as `ssh -i <key> -o IdentitiesOnly=yes` is judged by asking `ssh -G` with those same options, so the host proven is the one git's ssh reaches. Git's order is followed: `GIT_SSH_COMMAND`, then `core.sshCommand`, then `GIT_SSH`.
- **Anything the proof cannot see through stays refused, with the reason.** That covers:
  - a wrapper program;
  - shell syntax or a variable (git runs the override through `sh -c`);
  - a destination or remote command in the override;
  - an `ssh` other than the one on PATH;
  - a jump host or a `ProxyCommand`, however it is spelled: the override's `ssh -G` answer is compared with the answer without it, so a proxy reached through a quoted `-o` or a `-F` config is refused too.
- **The local request names a route that can run.** When the remote's repository cannot be named, it says why and points at `delete-branch --remote-only <branch>` for a merged copy, or at that command with `--approval` and `--approval-team` for an unmerged one, instead of `--remote-only` review.
