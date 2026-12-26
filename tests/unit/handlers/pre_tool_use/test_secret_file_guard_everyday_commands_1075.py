"""Everyday commands with loops, moves and substitutions are not refused; a named secret beside them is."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import (
    _LITERAL_READ,
    _said,
)

from claude_code_hooks_daemon.core import Decision

_ = project

_EVERYDAY = {
    "move-then-check-ignore": "mv a_dir b_dir && git check-ignore b_dir/x",
    "move-then-log": "mv a_dir b_dir && git log -1",
    # `src` and `c` exist in the project: a move of a real folder is judged further (#1147).
    "move-a-real-folder-then-log": "mv src moved && git log -1",
    "move-a-real-folder-then-ls-files": "mv c moved && git ls-files",
    "move-a-real-folder-then-check-ignore": "mv src moved && git check-ignore moved/m.py",
    "move-a-real-folder-out-of-scratch": "mv src/ x/y/kept && git log -1 --oneline",
    "move-in-a-loop": "for s in a b; do mv scratch/$s kept/$s; done",
    "move-a-glob-then-find": "mv scratch/* kept/ && find kept -name '*.md'",
    "git-grep-in-a-loop": "for f in README.md NOTES.md; do git grep -n '' HEAD -- $f; done",
    "git-grep-quoted": "for f in README.md NOTES.md; do git grep -n '' HEAD -- \"$f\"; done",
    "git-grep-trimmed": "q=qml/A.qml:10; f=${q%:*}; git grep -n '' HEAD -- $f",
    "four-substitutions": (
        'S=scratch/s-1; for w in $S/app $S/fixes/*; do echo "$w: $(git -C "$w" branch --show-current)'
        ' $(git -C "$w" rev-parse --short HEAD) dirty=$(git -C "$w" status --porcelain | grep -c .)'
        ' gitdir=$(git -C "$w" rev-parse --git-common-dir)"; done'
    ),
    # The letters of a joined flag are no path (#839).
    "joined-flags-in-a-loop": 'for w in . src; do git -C "$w" status -sb; done',
    "grep-beside-a-date": 'echo "$(grep -c x README.md) $(git log -1 --date=short --format=%cd)"',
    "git-grep-while-read": (
        "bash -c 'git show HEAD:f | while read -r l; do "
        'git grep -qF -- "$l" origin/main -- "$f"; done\''
    ),
    "two-substitutions-one-with-a-grep-of-the-pipe": (
        't=$(git rev-parse x); echo "a b $(git cherry main $t | grep -c x)'
        ' $(git for-each-ref --contains $t refs/heads refs/remotes)"'
    ),
    "written-script-with-a-process-substitution": (
        "cat > run.sh <<'EOF'\n"
        "mapfile -t rest < <(git ls-files 'tests/test_*.py' | awk '$1 >= \"m\"')\n"
        'bash run-tests.sh "${rest[@]}"\n'
        "EOF\n"
        "ls -t out | awk 'NR<=3'"
    ),
}

#: Judged without any doubt left: all the guard needs is written in the command.
_SILENT = [
    "move-then-check-ignore",
    "move-then-log",
    "move-in-a-loop",
    "git-grep-in-a-loop",
    "git-grep-quoted",
    "grep-beside-a-date",
]


@pytest.mark.parametrize("name", _EVERYDAY)
def test_it_is_not_refused(project: Path, name: str) -> None:
    decision, said = _said(_EVERYDAY[name], project)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("name", _SILENT)
def test_what_the_command_writes_out_leaves_no_warning(project: Path, name: str) -> None:
    _, said = _said(_EVERYDAY[name], project)
    assert said == ""


@pytest.mark.parametrize("name", _EVERYDAY)
@pytest.mark.parametrize("order", ["before", "after"])
def test_a_named_secret_beside_it_is_refused(project: Path, name: str, order: str) -> None:
    parts = [_LITERAL_READ, _EVERYDAY[name]]
    decision, said = _said("; ".join(parts if order == "before" else parts[::-1]), project)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize(
    "command",
    [
        "mv x moved && grep -R foo moved",
        "mv x moved && grep -R foo moved/sub",
        "mv x moved; cat moved/sub/*",
    ],
)
def test_a_moved_protected_folder_is_never_read_in_silence(project: Path, command: str) -> None:
    decision, said = _said(command, project)
    assert decision is Decision.DENY or said, "a read of the moved folder passed without a word"
