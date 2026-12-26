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
    "cd sub && wc -l * && cd ..",
    "cd sub && wc -l * && cd -",
    "cd sub; wc -l *; cd ..",
    "cd sub\nwc -l *\ncd - >/dev/null\n",
    "pushd sub && wc -l *",
    "pushd sub && wc -l * && popd",
    "pushd sub >/dev/null && wc -l * && popd >/dev/null",
    "pushd sub > /dev/null; wc -l *; popd > /dev/null",
    "pushd sub && cd . && wc -l * && cd .. && popd",
    "for d in sub; do (cd $d && wc -l *); done",
    'for d in sub ./sub/; do (cd "$d" && wc -l *); done',
    'for d in sub\ndo\n  echo "== $d"; (cd "${d}" && wc -l *)\ndone',
    "for d in sub; do (cd $d && wc -l * && cd ..); done",
    "D=sub; cd $D && wc -l *",
    'D=sub && cd "$D" && wc -l *',
    'D="sub"\nE=x\ncd "${D}"\nwc -l *',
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
    "cd sub && cd .. && wc -l * && cd sub",
    "cd sub && wc -l ../* && cd ..",
    "cd sub && cd - && wc -l * && cd -",
    "pushd real && wc -l * && popd",
    "pushd sub && popd && wc -l *",
    "pushd sub && popd && wc -l * && popd",
    "pushd sub && pushd +1 && wc -l *",
    "pushd sub && pushd && wc -l *",
    "pushd nowhere; wc -l *",
    "pushd -n sub && wc -l *",
    "pushd +1 && wc -l *",
    "cd sub && trap 'wc -l *' EXIT; cd ..",
    "cd sub && while ls; do wc -l *; cd ..; done",
    "pushd sub & wc -l *",
    "for d in sub real; do (cd $d && wc -l *); done",
    "for d in sub .; do (cd $d && wc -l *); done",
    "for d in sub nowhere; do (cd $d; wc -l *); done",
    "for d in sub; do (cd $d && wc -l ../*); done",
    "for d in sub; do (cd $d); wc -l *; done",
    "for d in sub; do (cd $d && ls); done; wc -l *",
    "for d in sub; do echo *; (cd $d && ls); done; wc -l *",
    "for d in sub; do (cd $e && wc -l *); done",
    "for d in *; do (cd $d && wc -l *); done",
    "for d in sub; do (d=.; cd $d && wc -l *); done",
    "for HOME in sub; do (cd && wc -l *); done",
    "D=real; cd $D && wc -l *",
    "D=sub; D=.; cd $D && wc -l *",
    "D=sub; cd $E && wc -l *",
    "D=sub wc -l *",
    "D=sub; wc -l *",
    "D=sub; cd '$D'; wc -l *",
    "D='sub x'; cd $D; wc -l *",
    "D=nowhere; cd $D; wc -l *",
    "D=..; cd sub && cd $D && wc -l *",
    "D=..; cd sub && wc -l $D/*",
    "CDPATH=real; cd sub; wc -l *",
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
