# Callout: with a git older than 2.31 plan numbers are locked across worktrees

**Plan**: 00672

**Audience**: client projects

**`mkplan.bash` finds the shared lock with an old git too (issue #992).** A git older than 2.31 does not know the option the script asked with, so each worktree took a lock of its own and every run printed a warning. The script now asks again in the plain form.
