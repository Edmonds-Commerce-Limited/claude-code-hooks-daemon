Origin: worktree s2-accept, ignored scratch file rewalk/scripts/probe_a3_delete.py

```python
"""A3 extra: does the release's destructive_git allow deleting a pushed, unmerged agent branch?"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

repo = Path(sys.argv[1])
subprocess.run(["git", "-C", str(repo), "branch", "-q", "agent-three", "origin/agent-work"], check=True)
handler = DestructiveGitHandler()
for flag in ("-d", "-D"):
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": f"git branch {flag} agent-three"},
        "cwd": str(repo),
    }
    matched = handler.matches(event)
    verdict = handler.handle(event).decision.value if matched else "not matched (allowed)"
    print(f"git branch {flag} on a pushed unmerged branch: {verdict}")

```
