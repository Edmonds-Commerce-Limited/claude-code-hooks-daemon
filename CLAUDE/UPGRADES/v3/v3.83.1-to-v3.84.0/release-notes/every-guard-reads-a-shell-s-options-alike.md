# Callout: every guard reads a shell's options alike

**Plan**: 00672
**Audience**: everyone

**A command behind `bash -euo pipefail -c '...'` is now judged like one behind `bash -c '...'`** (issue #1090). `bash_safe_mode` asks for that form, but some guards read the options on their own, stopped at the word `pipefail` and did not look into the body. They now share one reader that follows bash, also for `-c -x` and `-euoc pipefail`. Expect a refusal where such a body holds a command these refuse:

- `long_running_command_guard`, such as a test run without a time limit
- `root_recursion_guard`, `project_containment` and the `gh ... view` comment guards
- the guards that ask which git command runs, such as `branch_creation_guard`

**The text of a teamchat message sent from a quoted heredoc is no longer read as commands by `long_running_command_guard`.** It named the first word of each line as a command without a time limit.
