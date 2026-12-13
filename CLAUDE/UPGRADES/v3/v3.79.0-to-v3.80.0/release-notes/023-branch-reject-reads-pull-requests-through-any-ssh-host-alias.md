# Callout: `branch-reject --remote-only` reads pull request state through any ssh host alias

**Plan**: 00665
**Audience**: everyone

When a remote's URL uses an ssh config `Host` alias (for example `git@work:owner/repo.git`), the branch-reject remote route now reads the alias's `HostName` from `ssh -G <alias>`, which prints the resolved ssh config and opens no connection. An alias that reaches `github.com` (or `ssh.github.com`) is read as `github.com`, so the pull request state is read from the right repository. Before, only the `github.com-<suffix>` alias form was recognised, and any other alias reached `gh -R` as the host and failed.

An alias that reaches another server, an unreadable ssh config and a missing `ssh` binary leave the host as written, and `gh` refuses it as before.
