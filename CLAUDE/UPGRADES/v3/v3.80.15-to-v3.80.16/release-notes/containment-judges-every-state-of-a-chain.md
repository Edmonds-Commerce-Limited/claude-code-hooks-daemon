# Callout: a write after a conditional cd or assignment is judged in every state

**Plan**: none (GitHub #1033)
**Audience**: operators

`project_containment` read a Bash chain only where every conditional step ran. So `cd <root> && out=../o.txt; printf x > "$out"` was allowed, although `out` is set and the write lands outside the repository whether or not the `cd` succeeds. A command's variables are now read in two states: where every conditional step ran, and where one did not. A write target that either state places outside the repository root is denied. A target a state cannot place, such as a variable whose value is unknown once a step fails, is allowed with one advisory line naming the step and the target.

What persists across a chain follows the shell. A standalone assignment, and `export`, `declare`, `typeset`, `local` or `readonly` of `NAME=value`, persist. A prefix assignment (`NAME=value cmd`) applies to its own command only. A subshell, a pipeline stage and a `$(...)` keep their assignments to themselves. `+=`, `read`, `for`, `printf -v`, `mapfile`, `getopts`, `unset` and a function body leave the name unknown.

The existing denials of a write after a failed `cd` are unchanged. One limit remains: a `cd` into a literal directory that does not exist when the hook runs is read as succeeding.
