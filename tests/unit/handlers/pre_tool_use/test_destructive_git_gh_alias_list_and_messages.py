"""GitHub #757 (B) through the handler: the shapes are allowed and a deny names its token.

`gh alias list` and a quoted message piped to `teamchat` were denied as
R-GIT-PUSH-DELETE-REMOTE, and the deny named no token, so the false positive could
not be diagnosed. Both are allowed now; a real remote delete stays denied, and a
command refused because it could not be read says which trigger token it carried.
"""

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _payload(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _decision(command: str, cwd: Path) -> tuple[Decision, str]:
    handler = DestructiveGitHandler()
    payload = _payload(command, cwd)
    if not handler.matches(payload):
        return Decision.ALLOW, ""
    result = handler.handle(payload)
    return result.decision, result.reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "gh alias list",
        "printf '%s\\n' 'Queue change: read the repro, a for-loop of job reads through gh api "
        "and gh alias list are denied as a remote branch delete' | timeout 28 teamchat say "
        "--to-coordinator --team hooks-daemon",
    ],
    ids=["alias-list", "message-to-teamchat"],
)
def test_the_shapes_are_allowed(command: str, tmp_path: Path) -> None:
    assert _decision(command, tmp_path)[0] == Decision.ALLOW


def test_a_real_remote_delete_is_still_denied(tmp_path: Path) -> None:
    decision, _reason = _decision("gh api -X DELETE repos/o/r/git/refs/heads/feature", tmp_path)
    assert decision == Decision.DENY


@pytest.mark.parametrize(
    "command",
    ["gh alias set rm 'pr merge -d'", "true && gh alias set rm 'pr merge -d'"],
    ids=["single-step", "in-a-list"],
)
def test_an_unreadable_refusal_names_its_trigger_token(command: str, tmp_path: Path) -> None:
    decision, reason = _decision(command, tmp_path)
    assert decision == Decision.DENY
    assert "`alias`" in reason
