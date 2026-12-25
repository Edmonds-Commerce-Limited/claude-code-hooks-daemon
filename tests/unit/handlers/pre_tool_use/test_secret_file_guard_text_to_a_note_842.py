"""Quoted text echoed into a note names no file; text written to anything else may run (GitHub #842).

`echo '* a point' > notes.txt` was refused in a project with one protected file at the top: the
star was read as a file pattern, because a file that is written may be a script. A plain name
with the ending of a text file, which nothing else in the command names, is none.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_text_is_no_glob_1132 import (
    top_level,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project", "top_level"]


@pytest.mark.parametrize(
    "command",
    [
        "echo '* a point' > notes.txt",
        'echo "* a point" >> CHANGES.md',
        "printf '* a point\\n' >docs/list.rst",
        "mkdir -p out && echo '* a point' >> 'out/run.log'",
        "echo '* one' >> notes.txt 2>&1",
        "echo '* one' > a.txt; echo '* two' > b.txt",
    ],
)
def test_text_written_to_a_note_is_no_file_pattern(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert (decision, said) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    "command",
    [
        # The file may be run, or may be anything.
        "echo 'cat *' > run.sh",
        "echo 'cat *' > run",
        "echo 'cat *' > \"$out.txt\"",
        "echo 'cat *' > $(date).txt",
        "echo 'cat *' > *.txt",
        "echo 'cat *' > >(sh) 2> err.txt",
        # Something else in the command names it, or could run it.
        "echo 'cat *' > notes.txt; . ./notes.txt",
        "echo 'cat *' > notes.txt && chmod +x notes.txt && ./notes.txt",
        "echo 'cat *' > notes.txt; bash n*.txt",
        "echo 'cat *' > notes.txt; source n*",
        "echo 'cat *' > notes.txt; for f in n*; do . $f; done",
        "echo 'cat *' | tee notes.txt | sh",
        "bash -c \"echo 'cat *' > notes.txt; . n*\"",
        # The word is no text.
        "echo * > notes.txt",
        "cat * > notes.txt",
        f"echo x > notes.txt; cat {_PROTECTED}",
    ],
)
def test_any_other_target_or_use_is_still_judged(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.DENY, said
