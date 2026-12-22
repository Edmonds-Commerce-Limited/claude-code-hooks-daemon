"""A relative target after a leading `cd` is placed where the `cd` lands (GitHub #1033, part 1).

`cd <dir> && prog > ../out.txt` writes `<dir>/../out.txt`. The report had the guard
join `..` to the tool's cwd instead and deny an in-root write as outside the root.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_project_containment import (
    _bash,
    _project_root,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)

_ = (_project_root, _reset_disclosure_tracker, handler)

_CLONE = "/repo/untracked/scratch/s1/gate/clone"


class TestARelativeTargetFollowsTheCd:
    @pytest.mark.parametrize(
        "command",
        [
            # The issue's command, with placeholder paths.
            f"cd {_CLONE} && /repo/venv/bin/python scripts/qa/llm_qa.py --resume changed "
            "> ../changed2.txt 2>&1",
            f"cd {_CLONE} && echo x > ../out.txt",
            f"cd {_CLONE} && echo x > ../../out.txt",
            f"G=/repo/untracked/scratch/s1/gate && cd $G/clone && echo x > ../out.txt",
        ],
    )
    def test_an_in_root_write_is_allowed(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo")) is False


class TestALiteralAssignedAfterTheCdIsPlaced:
    """Seen live while working #1033: `cd D && O=<literal> && ... > $O/f` was reported unplaced."""

    @pytest.mark.parametrize(
        "command",
        [
            f"cd {_CLONE} && O=/repo/untracked/scratch/s1 && echo x > $O/f.txt",
            f"cd {_CLONE} && V=/repo/a && O=/repo/untracked/scratch/s1 && echo x > $O/f.txt",
        ],
    )
    def test_the_target_is_placed_in_root(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        result = handler.handle(_bash(command, cwd="/repo"))
        assert handler.matches(_bash(command, cwd="/repo")) is False
        assert not any("not known until the command runs" in note for note in result.context)

    def test_an_out_of_root_literal_after_the_cd_is_denied(
        self, handler: ProjectContainmentHandler
    ) -> None:
        command = f"cd {_CLONE} && O=/tmp/x && echo x > $O/f.txt"
        assert handler.matches(_bash(command, cwd="/repo")) is True

    @pytest.mark.parametrize(
        "command",
        [
            # Six levels up from the clone is the parent of /repo.
            f"cd {_CLONE} && echo x > ../../../../../../out.txt",
            "cd /tmp && echo x > out.txt",
            f"cd {_CLONE} && echo x > /tmp/out.txt",
        ],
    )
    def test_an_out_of_root_write_is_still_denied(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        hook_input: dict[str, Any] = _bash(command, cwd="/repo")
        assert handler.matches(hook_input) is True
