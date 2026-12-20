# Callout: a quoted gh view piped into a shell behind a wrapper is judged as a command

**Plan**: none (GitHub #974)
**Audience**: operators

For anyone relying on the gh issue/PR comment guards: a quoted `gh issue view` or `gh pr view` mention is read as text unless the command hands it to a shell. A pipe into `bash` or `sudo bash` counted as handing it to a shell. A pipe into a shell started through a wrapper did not: `sudo -u root bash`, `doas -u root sh`, `env bash`, `env FOO=1 sh`, `nice bash`, `timeout 5 bash`, `command bash` and `nohup bash`. A view piped into one of those was allowed without its comments. Each pipe stage is now read past its `NAME=value` words and its command wrappers, using each wrapper's own flag grammar from the shared wrapper table, and the program it reaches decides. A wrapped program that is not a shell (`sudo -u root grep`, `timeout 5 jq`) still reads the text as data. Nothing you configure changes.
