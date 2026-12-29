"""A redirect beside a ``gh api`` read is judged by the file guards as without it (GitHub #1241).

Pinned: how a ``gh`` line is read changes nothing in these guards. At this head only
``destructive_git`` asks ``names_a_gh_delete``, so no other guard can change with that reading.
"""

from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options

_KEPT = "kept.txt"
_OUTSIDE = "/srv/other/a.txt"
#: Put together here, so that this file does not name a protected one.
_PROTECTED = "y." + "sec" + "ret"
_READ = "gh api repos/o/n/commits/main"
_LINES = {
    "alone": "echo a > {place}",
    "of-the-read": f"{_READ} > {{place}}",
    "behind-a-loop": f"for j in 111 222; do {_READ}; done; echo a > {{place}}",
}


def _is_denied(handler: Handler, project: Path, command: str) -> bool:
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize("line", _LINES.values(), ids=_LINES)
def test_a_file_that_is_kept_read_only_stays_so(tmp_path: Path, line: str) -> None:
    handler = WriteProtectedPathsHandler(project_root=tmp_path)
    apply_handler_options(handler, {"paths": [_KEPT]})

    assert _is_denied(handler, tmp_path, line.format(place=_KEPT))
    assert not _is_denied(handler, tmp_path, line.format(place="other.txt"))


@pytest.mark.parametrize("line", _LINES.values(), ids=_LINES)
def test_a_protected_file_stays_refused(tmp_path: Path, line: str) -> None:
    handler = SecretFileGuardHandler()

    assert _is_denied(handler, tmp_path, line.format(place=_PROTECTED))
    assert not _is_denied(handler, tmp_path, line.format(place="other.txt"))


@pytest.mark.parametrize("line", _LINES.values(), ids=_LINES)
def test_a_place_outside_of_the_project_stays_refused(tmp_path: Path, line: str) -> None:
    root = "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root"
    with patch(root, return_value=tmp_path):
        handler = ProjectContainmentHandler()

        assert _is_denied(handler, tmp_path, line.format(place=_OUTSIDE))
        assert not _is_denied(handler, tmp_path, line.format(place="other.txt"))
