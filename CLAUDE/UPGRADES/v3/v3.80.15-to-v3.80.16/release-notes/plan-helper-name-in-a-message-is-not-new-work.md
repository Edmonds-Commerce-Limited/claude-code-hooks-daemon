# Callout: Naming the plan helper in a message is no longer new work at the branch cap

**Plan**: none (GitHub #1058)
**Audience**: operators

With the open branch pool at its refusal point, R-BRANCH-WIP-CAP refused any Bash command whose text contained the plan scaffolder's file name, as if it made a new plan. So a commit whose message named the helper was refused, and the plan records whose pull request would free a slot could not be committed.

Now the name is judged per simple command, and the reading fails closed: a mention is harmless only in a known text position. Those positions are the value of `-m`, `--message`, `-F` or `--file` on `git commit`, `tag` or `merge`; `--body`, `--title`, `-b` or `-t` on `gh`; and any operand of `echo`, `printf`, `cat`, `grep`, `ls`, `wc`, `head`, `tail`, `stat`, `realpath`, `readlink`, `basename`, `dirname`, `test`, `[` or `teamchat`. Anywhere else it counts as a run, including elsewhere in a `git` or `gh` command (`-c core.pager=`, `rebase --exec`), an assignment's value (`GIT_EDITOR=`), `rg --pre`, `source`, `find -exec` and anything the guard cannot classify. So does any mention in a command that also runs a shell script, a stdin shell, `xargs` or `parallel`, since the name can reach those through a file or a pipe. The cost, accepted, is a false refusal such as `git add` of the helper itself, and only while the pool is over its cap. `--help` and `-h` now count as a run that makes no plan when either is the helper's only argument, and `--journal` when it is the first, as the helper itself reads them.
