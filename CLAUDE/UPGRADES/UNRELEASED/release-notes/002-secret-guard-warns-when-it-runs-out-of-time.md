# Callout: the secret guard warns, not denies, when it runs out of time

**Plan**: [00664](../../../Plan/00664-recursive-read-certain-roots/PLAN.md) phase 2a (GitHub #849)
**Audience**: operators

A Bash command the secret-file guard cannot finish judging is allowed again, with a warning that says the command took too long to judge (or reached a size limit, or hit an internal error) and that only literal protected names were checked. Since v3.80.0 such a command was denied, so on a large or loaded checkout ordinary commands such as `mv a b && git merge origin/main`, or a chain of `git add` and `git commit`, were refused for the time they took. A literal protected path or name in the command is still refused on this path, so padding a command to make it slow does not carry one through. `git merge` and `git pull` after a move are also no longer read as a walk of the whole tree through its links; a merge strategy (`-s`, `-X`), `--rebase`, pull's `--upload-pack` or a global `-c` still are. Still denied until the next release: a recursive read whose starting directory the guard cannot place (reversing that is phase 2b of the same plan).
