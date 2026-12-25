# Callout: a tag the command deletes holds nothing

**Plan**: 00672
**Audience**: everyone with `destructive_git` enabled

**A worktree removal no longer counts a ref the same command deletes or moves as holding the worktree's commit** (issue #1121). `git tag -d t && git worktree remove wt` was allowed when `t` was the only other name of the commit, and lost it.

It covers `git tag -d` and `-f`, `git update-ref`, `git branch -r -d` and `git remote remove`, before or after the removal, and a recursive `rm` of the worktree too. When the name is only known to the shell (`git tag -d "$T"`), no ref of that kind counts. The removal passes when another branch, tag or live remote branch holds the commit.
