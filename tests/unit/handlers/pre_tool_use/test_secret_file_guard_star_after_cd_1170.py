"""A star after a change of folder is judged by the new folder (GitHub #1170).

``cd sub && wc -l *`` opens what lies in ``sub``. It was matched against the folder the command
started in, so a protected file there refused it although ``sub`` holds none.
Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: ``real`` holds a protected file and so does the starting folder; ``sub`` holds none.
HARMLESS = [
    "cd sub && wc -l *",
    "cd sub && cat *",
    "cd sub && ls -l * && head -3 *",
    "cd sub && wc -l ./*",
    "cd ./sub/ && wc -l *",
    "cd real/../sub && wc -l *",
    "cd real && cd ../sub && wc -l *",
    "cd sub; wc -l *",
    "cd sub\nwc -l *",
    "(cd sub && wc -l *)",
    "mkdir out && cd out && wc -l *",
    "mkdir -p out/a && cd out/a && touch x && wc -l *",
]

REACHING = [
    "wc -l *",
    "cd real && wc -l *",
    "cd sub && cd .. && wc -l *",
    "cd sub && wc -l * ../*",
    "(cd sub && ls); wc -l *",
    "cd sub || wc -l *",
    "cd nowhere; wc -l *",
    "wc -l * && cd sub",
    "cd sub && wc -l ../real/*",
    "bash -c 'cd sub'; wc -l *",
    "cd sub & wc -l *",
    "cd sub | wc -l *",
    "mkdir out && cd out; wc -l *",
    "mkdir out && wc -l *",
    "mkdir out && cd out && wc -l ../*",
    "mkdir out && cd out && cd .. && wc -l *",
    "mkdir out && cd out && cp ../* . && wc -l *",
    "mkdir -p real && cd real && wc -l *",
    "mkdir sub && cd sub && wc -l x; cat *",
    "mkdir sub && cd sub && wc -l x\ncat *",
    "mkdir a/b && cd a/b && wc -l x; cat *",
    "mkdir a/b && cd a/b && wc -l x || cat *",
    "mkdir a/b && cd sub; cat *",
    "mkdir -p out && cd out && ls & cat *",
]


@pytest.fixture
def folders(project: Path) -> Path:
    (project / "sub").mkdir()
    (project / "sub" / "plain.txt").write_text("text\n")
    return project


@pytest.mark.parametrize("command", HARMLESS)
def test_a_star_in_a_harmless_folder_is_allowed(folders: Path, command: str) -> None:
    assert _bash(folders, command) is Decision.ALLOW


@pytest.mark.parametrize("command", REACHING)
def test_a_star_that_reaches_a_protected_file_stays_refused(folders: Path, command: str) -> None:
    assert _bash(folders, command) is Decision.DENY
