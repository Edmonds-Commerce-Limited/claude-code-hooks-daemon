# Callout: the branch guard says when no cap applies

**Plan**: 00672
**Audience**: everyone

**A branch made in another repository inside the project, such as a submodule or a clone, draws an advisory** (issue #1112). `branch_creation_guard` counts only the project's own branches. It let such a branch pass without a word, which read as if there were room under the cap.

The advisory names the repository and comes once per session for each. Nothing more is refused: the project's caps are not that repository's rules.
