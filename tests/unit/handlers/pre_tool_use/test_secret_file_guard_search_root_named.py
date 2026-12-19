"""A recursive-read deny names the root of the command that reached the protected entry (#927).

The root is a word of the command (or the place it resolves to), so naming it says which
part of a many-rooted command to change. How the entry was reached is described without
naming it: under the root itself, or behind a link below it. The protected entry's own
name is never echoed. A root that is itself a protected name is not named either.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use import (
    test_secret_file_guard_git_after_computed_cd as computed_cd,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_ = project
#: The computed-cd module's project, under its own name so it does not shadow `project`.
#: pytest sets this on a fixture at runtime; its typed fixture object does not declare it.
_WRAPPED = "__wrapped__"
_computed_project = pytest.fixture(name="computed_project")(getattr(computed_cd.project, _WRAPPED))


@pytest.fixture
def linked(computed_project: computed_cd.Project) -> computed_cd.Project:
    """That project with its link index built: ``sub/dl`` leads to the protected file."""
    computed_cd._built(computed_project)
    return computed_project


_ROOT_LINE = "Root that reached it:"
_THROUGH_LINK = "behind a link below it"
_UNDER_ROOT = "inside it, not through a link"


@pytest.mark.parametrize("command", ["grep -R foo x", "grep -R foo src x", "tar -cf o.tar x"])
def test_the_root_that_reached_it_is_named(project: Path, command: str) -> None:
    # The protected entry (a file, or a link the index lists by its target) is in `x`.
    decision, reason = _judge(command, project)
    assert decision == Decision.DENY
    assert f"{_ROOT_LINE} `x`" in reason
    assert _UNDER_ROOT in reason
    assert _PROTECTED not in reason


def test_a_file_behind_a_directory_link_is_said_to_be_behind_a_link(
    linked: computed_cd.Project,
) -> None:
    # `sub/dl` links to a directory outside the project that holds the protected file.
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "grep -R foo sub"},
        "cwd": str(linked.root),
    }
    assert handler.matches(hook_input)
    reason = handler.handle(hook_input).reason or ""
    assert f"{_ROOT_LINE} `sub`" in reason
    assert _THROUGH_LINK in reason
    assert _PROTECTED not in reason


def test_a_root_outside_the_start_directory_is_named_by_its_full_path(project: Path) -> None:
    decision, reason = _judge("@c grep -R foo ../x", project)
    assert decision == Decision.DENY
    assert f"{_ROOT_LINE} `{project / 'x'}`" in reason


def test_the_remedy_fits_any_reader_not_only_grep(project: Path) -> None:
    _decision, reason = _judge("tar -cf o.tar x", project)
    assert "Hand the command a narrower directory" in reason
