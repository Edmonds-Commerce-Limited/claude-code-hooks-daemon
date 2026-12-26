# Callout: The commit gates work for a project in a folder of a larger repository

**Plan**: 00672

**Audience**: everyone

When the project (the folder with `.claude/hooks-daemon.yaml`) is a folder of a larger repository, four commit gates took each commit for one of another repository and said nothing: documentation QA, plan QA, the staged syntax check and the vendored documents check. They and the new pinned release check judge the project's part of the commit, wherever in the repository the commit runs, and leave files outside the project alone. The reports of a weakened guard configuration, at a commit and at session start, find the project's configuration there too. A commit that went through before can now be denied for a fault in the project's own files.
