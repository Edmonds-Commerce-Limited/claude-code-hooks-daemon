# Callout: Rebuildable directories follow the package manager's settings

**Plan**: 00672

**Audience**: client projects

**A typed `git worktree remove` now reads where the package manager writes its rebuildable output (issue #956).** With a committed manifest and lock file, these committed settings are followed: `build.target-dir` in `.cargo/config.toml`, `BUNDLE_PATH` in `.bundle/config`, and the `node_modules/` of each workspace member named in `package.json` or `pnpm-workspace.yaml`. Composer's `vendor-dir` and `bin-dir` were read before.

A directory with a committed file or a git clone in it still blocks. When a setting moves the directory, also to a place outside the project, the default place is no longer taken for output. For a layout no manager describes, name the directory in `branches.cleanup_after_merge.regenerable`. The daemon's own automatic removals are unchanged: any ignored file still keeps the worktree.
