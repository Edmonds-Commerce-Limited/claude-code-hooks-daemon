# Callout: a refused direct push now names single-branch mode

**Plan**: none (GitHub #918)
**Audience**: operators

- **A repository that commits straight to its default branch is pointed at its setting.** R-GIT-PUSH-NON-MERGE-DEFAULT (the agent-side push guard and the git pre-push hook, which print the same fix) now says that for a repository which never uses pull requests the owner can set `branches.mode: single-branch`; the handler reference and the example config say so beside `allow_direct_commits`. Before, it named only the handler option `allow_direct_commits`, so a no-pull-request repository reached for that narrower guard weakening first.
- **What each setting does.** `branches.mode: single-branch` lets direct pushes through and declares there are no feature branches (creating a named branch is then refused). `allow_direct_commits: true` only lets direct commits through. Either is the owner's decision.
- **If your repository commits directly to its default branch and is not yet in single-branch mode,** ask its owner to set `branches.mode: single-branch` in `.claude/hooks-daemon.yaml` before the next push to the default branch.
