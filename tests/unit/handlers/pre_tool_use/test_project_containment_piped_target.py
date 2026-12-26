"""A relative target behind a pipe is placed where the ``cd`` before the pipeline lands."""

from __future__ import annotations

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

_CLONE = "/repo/untracked/scratch/s1/clone"


@pytest.mark.parametrize(
    "command",
    [
        f"cd {_CLONE} && make | tee ../log.txt",
        "cd untracked/scratch/s1/clone && make | tee ../log.txt",
        f"cd {_CLONE} && make 2>&1 | tee ../log.txt | grep -c ok",
        f"cd {_CLONE} && make | cat > ../log.txt",
    ],
)
def test_a_target_inside_the_project_is_allowed(
    handler: ProjectContainmentHandler, command: str
) -> None:
    assert handler.matches(_bash(command, cwd="/repo")) is False


@pytest.mark.parametrize(
    "command",
    [
        "cd / && make | tee log.txt",
        "cd /repo && make | tee ../log.txt",
        f"cd {_CLONE} && make | tee ../../../../../log.txt",
        f"cd {_CLONE} && make | tee /tmp/log.txt",
        "make | tee ../log.txt",
        # Where the `cd` may fail, the target is placed from the start as well.
        f"cd {_CLONE}; make | tee ../log.txt",
    ],
)
def test_a_target_outside_the_project_is_refused(
    handler: ProjectContainmentHandler, command: str
) -> None:
    assert handler.matches(_bash(command, cwd="/repo")) is True
