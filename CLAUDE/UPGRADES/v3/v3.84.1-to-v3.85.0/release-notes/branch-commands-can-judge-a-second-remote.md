# Callout: Branch commands can judge a second remote

**Plan**: 00672

**Audience**: client projects

**`delete-branch`, `branch-sweep` and `branch-reject` take `--on-remote NAME` and judge that remote instead of `branches.remote` for one run (issue #955).** Until now a project whose branches live on two remotes could prove branches merged on only one of them.

The run uses that remote's own default branch and the project's `integration_lines`. The project's own default branch stays protected, and `branch-sweep --clean` on another remote leaves every local branch alone. Votes and the `refuse_after` count were already kept per remote.

A remote whose default branch is not recorded here is not judged: the command stops and names `git remote set-head NAME --auto`, which records it.
