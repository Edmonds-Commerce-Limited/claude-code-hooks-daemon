"""The worktree documents send nobody to a daemon inside a worktree (GitHub #1030).

No daemon runs in a linked worktree and `bin/hooks-daemon` refuses there, so a step that
installs, restarts or stops one is a step that cannot succeed.
"""

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_DOCUMENTS = (
    "src/claude_code_hooks_daemon/install/templates/core/Worktree.core.md",
    "CLAUDE/core/Worktree.core.md",
    "CLAUDE/Worktree.md",
    "CLAUDE/AgentTeam.md",
    "scripts/setup_worktree.sh",
)
#: A daemon command named by a worktree's own path, or the older instructions in words.
_DAEMON_IN_A_WORKTREE = re.compile(
    r"\$\{?\w*(?:WT|WORKTREE_DIR)\}?/\S*bin/hooks-daemon"
    r"|untracked/worktrees/\S*/bin/hooks-daemon"
    r"|provision the daemon in"
    r"|daemon installer here"
    r"|own daemon process"
    r"|bin/hooks-daemon from (?:inside )?that worktree",
    re.IGNORECASE,
)


@pytest.mark.parametrize("document", _DOCUMENTS)
def test_no_step_runs_a_daemon_inside_a_worktree(document: str) -> None:
    text = (_ROOT / document).read_text(encoding="utf-8")
    assert [match.group() for match in _DAEMON_IN_A_WORKTREE.finditer(text)] == []


@pytest.mark.parametrize(
    "line",
    [
        '"$WT/.claude/hooks-daemon/bin/hooks-daemon" stop',
        "$CHILD_WT/bin/hooks-daemon stop",
        "# ... re-run this project's daemon installer here ...",
        "/project/root/untracked/worktrees/w/.claude/hooks-daemon/bin/hooks-daemon restart",
        "Run the daemon CLI as ./bin/hooks-daemon from that worktree.",
    ],
)
def test_the_older_steps_are_recognised(line: str) -> None:
    assert _DAEMON_IN_A_WORKTREE.search(line)
