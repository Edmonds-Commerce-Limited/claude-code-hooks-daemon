"""A place only the running shell knows gives a warning, never a refusal (GitHub #1075).

Each row reads from a place the guard cannot work out. No row names a protected file, and the
project holds one, so a refusal would come from a stand-in for that place. What stands beside
the unknown place is still judged: a protected name, and a tree whose path is written out.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import (
    _LITERAL_READ,
    _said,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils.recursive_search import SEARCH_DIRECTORY_CAP

_ = project

_LINK = "makes a link"
_REPOSITORY = "which work tree git searches"
_TILDE = "this tilde names"
_MOVE = "after a move the guard cannot place"

#: The command -> what its warning says could not be told.
_UNKNOWN = {
    "git-c-variable": ('git -C "$X" grep foo', _REPOSITORY),
    "git-c-substitution": ('git -C "$(git rev-parse --show-toplevel)" grep foo', _REPOSITORY),
    "git-dir-variable": ('git --git-dir="$G" grep foo', _REPOSITORY),
    "git-config-worktree": ('git -c core.worktree="$W" grep foo', _REPOSITORY),
    "git-environment": ("GIT_WORK_TREE=$W git grep foo", _REPOSITORY),
    "git-grep-tilde": ("git grep foo -- ~-/n.md", _TILDE),
    "grep-tilde": ("cd src && grep -r foo ~-/docs", _TILDE),
    "glob-then-parent": ("grep -r foo */../src", "after a wildcard"),
    "link-to-a-variable": ('ln -s "$X" l1 && cat l1/n.md', _LINK),
    "link-to-a-variable-searched": ('ln -s "$X" l1 && grep -r foo l1', _LINK),
    "link-from-python": (
        "python3 -c \"import os, sys; os.symlink(sys.argv[1], 'l1')\" src && cat l1/m.py",
        _LINK,
    ),
    "seeded-worktree": ("bin/hooks-daemon seed-worktree wt1 && cat wt1/n.md", _LINK),
    "cd-extended-glob": ("shopt -s extglob; cd src/!(a) && grep -r foo .", _MOVE),
    "cd-glob-without-a-match": ("cd nosuch* && grep -r foo .", _MOVE),
    "cd-previous": ("cd - && grep -r foo .", _MOVE),
    "cd-previous-tilde": ("cd ~- && grep -r foo .", _MOVE),
    "pushd-alone": ("pushd && grep -r foo .", _MOVE),
}


@pytest.mark.parametrize("name", _UNKNOWN)
def test_it_warns_and_names_its_own_case(project: Path, name: str) -> None:
    command, case = _UNKNOWN[name]

    decision, said = _said(command, project)

    assert decision == Decision.ALLOW, said
    assert case in said
    others = {_LINK, _REPOSITORY, _TILDE, _MOVE} - {case}
    assert not [other for other in others if other in said]


@pytest.mark.parametrize("beside", [_LITERAL_READ, "grep -r foo {root}/x"])
@pytest.mark.parametrize("name", _UNKNOWN)
def test_what_is_written_out_beside_it_is_refused(project: Path, name: str, beside: str) -> None:
    command = f"{_UNKNOWN[name][0]}; {beside.format(root=project)}"

    assert _said(command, project)[0] == Decision.DENY


def test_an_absolute_path_given_to_a_moved_git_grep_is_refused(project: Path) -> None:
    command = f'git -C "$X" grep foo -- {project}/x'

    assert _said(command, project)[0] == Decision.DENY


def test_more_moves_than_the_guard_follows_give_a_warning(project: Path) -> None:
    moves = "; ".join(f"cd nowhere{n}" for n in range(SEARCH_DIRECTORY_CAP))

    decision, said = _said(f"{moves}; grep -r foo c", project)

    assert decision == Decision.ALLOW, said
    assert _MOVE in said


_PROGRAM_LINKS = [
    "python3 -c \"import os; os.symlink('{0}', 'l1')\"",
    'python3 -c \'import os; os.symlink("{0}", "l1")\'',
    "node -e \"require('fs').symlinkSync('{0}', 'l1')\"",
    'perl -e \'symlink "{0}", "l1"\'',
]


class TestALinkAProgramMakesWithBothEndsWrittenOut:
    """The link is followed, as one an ``ln -s`` makes is."""

    @pytest.mark.parametrize("target", ["x", "{root}/x"])
    @pytest.mark.parametrize("program", _PROGRAM_LINKS)
    def test_a_read_through_it_to_a_protected_file_is_refused(
        self, project: Path, program: str, target: str
    ) -> None:
        command = f"{program.format(target.format(root=project))} && grep -r foo l1"

        assert _said(command, project)[0] == Decision.DENY

    @pytest.mark.parametrize("read", ["cat l1/m.py", "grep -r foo l1", "cat README.md"])
    @pytest.mark.parametrize("program", _PROGRAM_LINKS)
    def test_a_read_through_it_to_a_clean_folder_is_allowed_in_silence(
        self, project: Path, program: str, read: str
    ) -> None:
        assert _said(f"{program.format('src')} && {read}", project) == (Decision.ALLOW, "")

    def test_a_link_beside_it_with_an_unknown_target_still_warns(self, project: Path) -> None:
        program = "python3 -c \"import os; os.symlink('src', 'l1'); os.symlink(t, 'l2')\""

        decision, said = _said(f"{program} && cat l2/m.py", project)

        assert decision == Decision.ALLOW, said
        assert _LINK in said


class TestAMoveThatCanBeWorkedOut:
    """Such a move is followed: the read is judged where it runs, in silence when it is clean."""

    @pytest.fixture
    def home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        home = tmp_path.resolve() / "home"
        (home / "other").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        return home

    @pytest.mark.parametrize(
        "command",
        [
            "cd ~/other && grep -r foo .",
            "cd ~ && grep -r foo .",
            "cd && grep -r foo .",
            "cd sr* && grep -r foo .",
            'cd "$(git rev-parse --show-toplevel)" && grep -r foo src',
        ],
    )
    def test_a_clean_place_is_allowed_in_silence(
        self, project: Path, home: Path, command: str
    ) -> None:
        assert _said(command, project) == (Decision.ALLOW, "")

    @pytest.mark.parametrize(
        "command",
        [
            "cd x* && grep -r foo .",
            "cd ~ && cd {root} && grep -r foo .",
            'cd "$(git rev-parse --show-toplevel)" && grep -r foo .',
            'cd "$X"; cd {root}/x && grep -r foo .',
            "cd ~/nowhere; grep -r foo .",
        ],
    )
    def test_a_place_over_a_protected_file_is_refused(
        self, project: Path, home: Path, command: str
    ) -> None:
        assert _said(command.format(root=project), project)[0] == Decision.DENY
