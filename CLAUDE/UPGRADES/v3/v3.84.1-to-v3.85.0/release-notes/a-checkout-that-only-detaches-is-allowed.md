# Callout: A checkout that only detaches is allowed

**Plan**: 00672

**Audience**: everyone

**`git checkout --detach <commit>` is allowed beside other commands, with the folder or the commit in a variable, and in a worktree with changed files (issue #1074).** It takes no path, and git refuses it where it would write over a changed or untracked file that is not ignored.

It is refused while a merge, cherry-pick, revert or rebase is in progress in the folder, because `git checkout` can end it. A folder that only the running shell knows, such as one in a variable, cannot be checked for that. With an option that forces it, or any other the daemon does not know, it is judged as before. So is a checkout without `--detach`.
