# Callout: A worktree named by a variable set in the same command is judged on its path

**Plan**: 00672

**Audience**: client projects

**`W=<path>; git worktree remove "$W"` is now judged like `git worktree remove <path>`.** It was refused because the guard did not read the variable. A removal that loses nothing goes through, and one that would lose work names what it would lose.

A variable whose value the command does not show, such as `W=$(pwd)`, is still refused.
