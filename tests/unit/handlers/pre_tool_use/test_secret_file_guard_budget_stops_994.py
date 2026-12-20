"""A move into a tree too big to scan for links warns, it never denies (GitHub #994).

Owner rule 41: budget and unknown cases warn, a real protected link denies. These are
the shapes refused on a working seat whose project held more directory links than the
link scan's cap, with no protected path anywhere in them: ``git -C`` at a literal
directory, a literal ``cd`` followed by a variable-built path, and a ``cd`` to a
variable. A scan stopped on its cap (the ``built`` and ``cold`` projects) is a doubt,
so each is allowed; one stopped on a directory it cannot list (``unlisted``) is not a
budget stop and may still deny. A literal protected name after the move is denied
whatever stopped the scan.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_unscanned_plain_words import (
    _PROTECTED,
    Project,
    _bash_denied,
    project,
)

_ = project


def _shapes(project: Project) -> list[str]:
    root = project.root
    return [
        f"git -C {root} grep -n 'Unscanned\\|Incomplete' -- sub",
        f"cd {root} && S=sub/s1 && rm -rf $S/x && mkdir -p $S/x",
        f"W={root}; S=$W/sub; cd $W && PYTHONPATH=$S:$W timeout 300 python -m pytest t.py",
        f"git -C {root} archive -o sub/h.tar HEAD sub && tar -xf sub/h.tar -C sub",
    ]


@pytest.mark.parametrize("which", range(4), ids=["git-C-grep", "cd-then-var", "cd-var", "archive"])
def test_a_reported_move_with_no_protected_path_is_not_denied_on_a_budget_stop(
    project: Project, which: int
) -> None:
    if project.unlisted:
        pytest.skip("an unlistable directory is not a budget stop")
    command = _shapes(project)[which]
    assert not _bash_denied(project, command), command


@pytest.mark.parametrize("which", range(4), ids=["git-C-grep", "cd-then-var", "cd-var", "archive"])
def test_a_literal_protected_name_after_the_move_is_still_denied(
    project: Project, which: int
) -> None:
    command = f"{_shapes(project)[which]} && cat {_PROTECTED}"
    assert _bash_denied(project, command), command
