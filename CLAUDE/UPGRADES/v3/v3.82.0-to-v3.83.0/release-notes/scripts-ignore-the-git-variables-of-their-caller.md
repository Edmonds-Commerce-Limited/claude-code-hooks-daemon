# Callout: the deployed scripts act on their own project, whatever repository the caller names

**Plan**: 00672
**Audience**: everyone

**`mkplan.bash`, `provision.sh`, the installer and the upgrade scripts no longer follow an inherited `GIT_DIR` into another repository** (issue #1158). Git sets that variable for the hooks it runs, and it wins over `git -C`. A plan made from such a place took its number from the other repository and raised the counter there, and a provision run added its remote to it.

Each script now clears `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR` and `GIT_INDEX_FILE` before its first command. `bin/hooks-daemon` does not clear them for its commands, because a commit hook may call it for the index of a partial commit.
