"""A glob below a variable is judged with the values the command gives it (GitHub #1128).

``for d in roles collections; do ls "./$d"/*; done`` reads two harmless folders. It was judged
with the variable cut out, as a glob of the folder above, which holds a protected file. A value
the command does not show may be empty, so there the folder above is still judged.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Every value leads to a folder without a protected file.
HARMLESS = {
    "loop": 'for d in roles collections; do ls "./$d"/*; done',
    "assignment": 'd=roles; ls "./$d"/*',
    "assignment-and": "d=roles && ls ./${d}/*",
    "two-level-loop": (
        "for d in roles collections; do for n in ./$d/*; do ln -s ../../$n vendor/$d/; done; done"
    ),
    "parent-then-value": 'for d in roles collections; do ls "../proj/$d"/*; done',
    "reassigned": "d=roles; ls ./$d/*; d=collections; ls ./$d/*",
}

#: A value leads to the protected file, or the command does not show the value.
REACHES_IT = {
    "one-value-of-a-loop": "for d in roles %s; do cat ./$d/*; done",
    "assigned": "d=%s; cat ./$d/*",
    "reassigned-to-it": "d=roles; cat ./$d/*; d=%s",
    "dot": "for d in roles .; do cat ./$d/*; done",
    "parent": "d=roles/..; cat ./$d/*",
    "parent-of-a-folder": "for d in roles ..; do cat ./roles/$d/*; done",
    "never-assigned": "cat ./$d/*",
    "empty": "d=; cat ./$d/*",
    "one-empty-value": "for d in roles ''; do cat ./$d/*; done",
    "from-a-substitution": "d=$(x); cat ./$d/*",
    "from-an-argument": "d=$1; cat ./$d/*",
    "read": "read -r d; cat ./$d/*",
    "assigned-in-a-branch-only": "x && d=roles; cat ./$d/*",
    "another-glob-beside-it": "for d in roles; do ls ./$d/*; cat ./*; done",
}


@pytest.fixture
def tree(project: Path) -> Path:
    for name in ("roles", "collections", "vendor"):
        (project / name).mkdir()
        (project / name / "a.txt").write_text("x\n")
    return project


class TestAGlobBelowAVariable:
    @pytest.mark.parametrize("command", HARMLESS.values(), ids=HARMLESS.keys())
    def test_with_harmless_values_it_is_allowed(self, tree: Path, command: str) -> None:
        assert _bash(tree, command) == Decision.ALLOW

    @pytest.mark.parametrize("command", REACHES_IT.values(), ids=REACHES_IT.keys())
    def test_with_a_value_that_reaches_the_file_it_is_refused(
        self, tree: Path, command: str
    ) -> None:
        assert _bash(tree, command.replace("%s", "real")) == Decision.DENY
