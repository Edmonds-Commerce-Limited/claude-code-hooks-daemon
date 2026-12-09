# Callout: no daemon is provisioned or installed in a linked git worktree

**Plan**: 00474
**Audience**: client projects

`provision.sh` (including its `--background` sync), `install.sh`, the install skill and `scripts/upgrade.sh` now refuse to run inside a linked git worktree (one whose git directory differs from the common directory), exiting non-zero and naming the main checkout whose install serves the repository. In such a worktree the session-start and status-line advice no longer suggests `bash .claude/provision.sh`; it says the worktree's hooks come from the main checkout, or that the session can carry on without the daemon. A plain checkout and the main worktree are unaffected. Addresses #597.
