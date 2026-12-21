"""GitHub #1009: a relocation verb inside a quoted path is not the program being run.

The verb pattern accepts an opening quote as command position (so `eval 'cp ...'`
is read) and a path prefix (so `/usr/bin/install ...` is read). Together they let
a quoted ARGUMENT whose path runs through a directory named like a verb read as
that verb: `cat "<worktree>/scripts/install/x.sh" tests/...` was denied as a
relocation. A program name ends at whitespace, a quote, a separator or the end of
the command, never at `/` or `.`.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.worktree_file_copy import (
    WorktreeFileCopyHandler,
)

_WT = "untracked/worktrees/fix1"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> object:
    reset_data_layer()
    yield
    reset_data_layer()


def _matches(command: str) -> bool:
    return bool(
        WorktreeFileCopyHandler().matches({"tool_name": "Bash", "tool_input": {"command": command}})
    )


class TestAVerbInsideAQuotedPathIsNotAProgram:
    @pytest.mark.parametrize(
        "command",
        [
            f'cat "{_WT}/scripts/install/relay.sh" tests/unit/a.txt',
            f"python -m pytest '{_WT}/tests/install/test_a.py' tests/unit/test_b.py",
            f'bash "{_WT}/scripts/install.sh" src/',
            f"wc -l '{_WT}/tests/cp/test_a.py' tests/",
            f'ls "{_WT}/src/mv/x.py" src/',
            f'head "{_WT}/docs/rsync/notes.md" tests/x',
        ],
    )
    def test_is_not_read_as_a_relocation(self, command: str) -> None:
        assert _matches(command) is False


class TestARealRelocationIsStillCaught:
    @pytest.mark.parametrize(
        "command",
        [
            f"cp {_WT}/src/a.py src/",
            f'"install" -m 644 {_WT}/src/a.py src/',
            f"/usr/bin/install {_WT}/src/a.py src/",
            f"eval 'install {_WT}/src/a.py src/'",
            f"sudo cp {_WT}/src/a.py src/",
            f'bash -c "cp {_WT}/src/a.py src/"',
            f"echo hi && mv {_WT}/tests/t.py tests/",
            f"x=$(cp {_WT}/src/a.py src/)",
            f"rsync -a {_WT}/src/ src/",
            # Bash still runs `cp` for each of these: only `/`, `.` and a word
            # character after the verb make it another word.
            f"cp${{IFS}}{_WT}/src/a.py src/",
            f"cp<{_WT}/src/a.py >src/a.py",
            f"cp\\\t{_WT}/src/a.py src/",
            f"cp>/dev/null {_WT}/src/a.py src/",
            f"cp{{,}} {_WT}/src/a.py src/",
        ],
    )
    def test_is_caught(self, command: str) -> None:
        assert _matches(command) is True
