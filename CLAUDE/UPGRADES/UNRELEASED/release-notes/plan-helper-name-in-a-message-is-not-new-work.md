# Callout: Naming the plan helper in a message is no longer new work at the branch cap

**Plan**: none (GitHub #1058)
**Audience**: operators

With the open branch pool at its refusal point, R-BRANCH-WIP-CAP refused any Bash command whose text contained the plan scaffolder's file name, as if it made a new plan. So a commit whose message named the helper was refused, and the plan records whose pull request would free a slot could not be committed. Now only a command that RUNS the helper counts: as the command word (after `cd ... &&`, assignments, `env`, `timeout` and similar wrappers), as the script a shell is given, inside `bash -c` code, or inside a command substitution. Its name inside an argument, such as a `git commit -m` value or a chat message body, runs nothing and is not judged. `--help` and `-h` join `--journal` as runs that make no plan, and the `--journal` exemption now applies to the run that carries it rather than to any `--journal` anywhere in the command.
