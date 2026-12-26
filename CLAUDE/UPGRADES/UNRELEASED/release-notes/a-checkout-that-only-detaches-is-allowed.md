# Callout: A checkout that only detaches is allowed

**Plan**: 00672

**Audience**: everyone

**`git checkout --detach <commit>` is allowed beside other commands, with the folder or the commit in a variable, and in a worktree with changed files (issue #1074).** It takes no path, and git itself refuses it where it would write over a changed file, so it discards nothing.

With an option that forces it, or any other the daemon does not know, it is judged as before. So is a checkout without `--detach`.
