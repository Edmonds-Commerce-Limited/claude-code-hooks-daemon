"""A guard judges a shell body the same behind every option form (GitHub #1090).

``bash -euo pipefail -c BODY`` is the prelude this project's own ``bash_safe_mode`` asks for. A
guard that reads the options on its own and stops at ``pipefail`` misses the body.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.pre_tool_use.gh_pr_comments import GhPrCommentsHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.long_running_command_guard import (
    LongRunningCommandGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.root_recursion_guard import (
    RootRecursionGuardHandler,
)

_FORMS = ["-c", "-euo pipefail -c", "-c -x", "-euoc pipefail", "+e -o pipefail -c"]

_CASES: list[tuple[type[Any], str]] = [
    (LongRunningCommandGuardHandler, "pytest tests"),
    (ProjectContainmentHandler, "echo x > /etc/foo"),
    (RootRecursionGuardHandler, "find / -name x"),
    (GhPrCommentsHandler, "gh pr view 3"),
]


@pytest.mark.parametrize("options", _FORMS)
@pytest.mark.parametrize(("guard", "body"), _CASES, ids=[case[0].__name__ for case in _CASES])
def test_the_body_is_refused_behind_every_form(
    guard: type[Any], body: str, options: str, tmp_path: Path
) -> None:
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": f"bash {options} '{body}'"},
        "cwd": str(tmp_path),
        "session_id": "11111111-1111-1111-1111-111111111111",
    }
    with patch.object(ProjectContext, "project_root", return_value=tmp_path):
        handler = guard()
        assert handler.matches(event)
        assert handler.handle(event).decision == Decision.DENY
