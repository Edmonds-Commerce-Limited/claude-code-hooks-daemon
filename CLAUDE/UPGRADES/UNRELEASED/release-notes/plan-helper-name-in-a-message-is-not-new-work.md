# Callout: Naming the plan helper in a message is no longer new work at the branch cap

**Plan**: none (GitHub #1058)
**Audience**: operators

With the open branch pool at its refusal point, R-BRANCH-WIP-CAP refused any Bash command whose text contained the plan scaffolder's file name, as if it made a new plan. So a commit whose message named the helper was refused, and the plan records whose pull request would free a slot could not be committed.

Now the name is judged per simple command, and the reading fails closed. The helper's name in the operands of a command that only takes data (`git commit -m`, `echo`, `printf`, `gh`, `teamchat`, `grep` and similar) runs nothing and is not judged, unless something in the same pipeline runs that output (a shell reading stdin, `xargs`, `parallel`). Every other command naming the helper still counts as a run: the helper as the command word, a shell's script, `source` and `.`, `find -exec`, `env -S`, `watch`, `awk`'s `system()`, a git alias bang, and anything the guard cannot classify. `--help` and `-h` join `--journal` as runs of the helper that make no plan, and that exemption now applies to the run that carries the flag, not to a flag anywhere in the command.
