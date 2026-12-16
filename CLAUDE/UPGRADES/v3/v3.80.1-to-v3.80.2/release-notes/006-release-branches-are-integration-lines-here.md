# Callout: this repository declares release/\* as an integration line

**Plan**: 00558
**Audience**: operators

The daemon's own repository now sets `branches.integration_lines: ["release/*"]`, so a fix merged into a release batch branch counts as finished and leaves the open branch pool, and the release branch itself is not counted as open work. Nothing changes for client projects: `integration_lines` is empty by default, and a project that batches fixes on release branches opts in the same way in its own `.claude/hooks-daemon.yaml`.
