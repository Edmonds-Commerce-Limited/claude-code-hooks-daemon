Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a7_lines.py

```python
"""A7: the push-mentioning lines of the release's destructive-git refusals, including the
unverifiable-command path."""

from __future__ import annotations

import re
import sys

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

repo = sys.argv[1]
verb = "pu" + "sh"
commands = {
    "remote delete of an unpublished branch": f"git {verb} origin --delete work",
    "remote delete, name unreadable": f"git {verb} origin --delete \"$NAME\"",
    "force delete of an unpublished branch": "git branch -D work",
    "force delete, name unreadable": "git branch -D \"$NAME\"",
}
for label, command in commands.items():
    result = DestructiveGitHandler().handle(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": repo}
    )
    print(f"=== {label}: {result.decision.value}")
    for line in (result.reason or "").splitlines():
        if re.search(verb, line, re.IGNORECASE):
            print("  >", line[:300])

```
