"""What a command's operands reach, placed lexically and looked up in the index (GitHub #994).

When a guard's full evaluation stops on time or size it warns, but a reach the in-memory
index can answer without walking the filesystem is not an unknown: a directory, a glob or
a recursive search that the index knows holds a protected file is still a finding. The
operands are placed from the hook's working directory, following only a literal ``cd``;
a word that cannot be placed (an expansion) is skipped, so it stays a warning.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils.lexical_reach import lexical_reach, lexical_reach_from
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex

_PATTERNS = ("*-opus-security-DETAIL*",)
_PLAN = "CLAUDE/Plan/00001-topic"
_ARTEFACT = f"{_PLAN}/topic-opus-security-DETAIL.md"


@pytest.fixture()
def project(tmp_path: Path) -> tuple[Path, ProtectedFileIndex]:
    protected_file_index.reset_index_cache()
    (tmp_path / _PLAN).mkdir(parents=True)
    (tmp_path / _ARTEFACT).write_text("raw")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "notes.txt").write_text("needle")
    index = index_project(tmp_path, _PATTERNS)
    yield tmp_path, index
    protected_file_index.reset_index_cache()


@pytest.mark.parametrize(
    "command",
    [
        "grep -R raw CLAUDE/Plan",
        "grep -r raw .",
        "grep -rn raw",
        "rg raw",
        "find . -type f",
        "cat CLAUDE/Plan/00001-topic/*",
        "grep -r raw CLAUDE/*",
        "bash scripts/run.sh CLAUDE/Plan",
        f"cat {_ARTEFACT}",
        "cd sub && grep -r raw ../CLAUDE",
        "cd CLAUDE && grep -R raw Plan",
        "X=1 grep -r raw CLAUDE",
        "true; grep -R raw CLAUDE | wc -l",
        "timeout 30 grep -r raw CLAUDE",
        "sudo -n cat CLAUDE/Plan/00001-topic/*",
        "tar -czf out.tgz CLAUDE",
        "cp -r CLAUDE/Plan copy",
        "cp -a CLAUDE copy",
        "bin/tool CLAUDE/Plan",
        "(grep -r raw CLAUDE/Plan)",
        "{ grep -r raw CLAUDE/Plan; }",
        "! grep -r raw CLAUDE",
        "python3 tools/x.py CLAUDE/Plan",
        "source tools/env.sh CLAUDE",
    ],
)
def test_a_reach_the_index_answers_is_found(
    project: tuple[Path, ProtectedFileIndex], command: str
) -> None:
    root, index = project
    assert lexical_reach(command, str(root), index) == _PATTERNS[0]


@pytest.mark.parametrize(
    "command",
    [
        "grep -R needle sub",
        "cat sub/*",
        "grep raw CLAUDE/Plan",
        "grep -a raw CLAUDE/Plan",
        "cat CLAUDE",
        "git add .",
        "git -C . commit -m 'the CLAUDE plan'",
        "ls -R CLAUDE",
        "mv CLAUDE/Plan elsewhere",
        "timeout 5 ls CLAUDE",
        # The give-up re-check never denies what the full evaluation allows (#994 review):
        # a module run or an inline body hands its operands to no script (GitHub #911).
        "python3 -m pytest CLAUDE/Plan",
        "python3 -Im pytest CLAUDE",
        "python3 -c 'print(1)' CLAUDE/Plan",
        "bash -c 'echo hi' CLAUDE",
        "node -e '1' CLAUDE",
        "cd - && grep -r raw .",
        "cd sub && grep -r needle .",
        'grep -r raw "$DIR"',
        "grep -r raw $(pwd)/sub",
        "cat CLAUDE/Plan/*.txt",
        "echo done",
    ],
)
def test_nothing_the_index_knows_is_reached(
    project: tuple[Path, ProtectedFileIndex], command: str
) -> None:
    root, index = project
    assert lexical_reach(command, str(root), index) is None


def test_a_link_out_of_the_project_is_an_unknown_not_a_reach(
    project: tuple[Path, ProtectedFileIndex], tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The index never listed what lies past a link out, so it is left to the advisory."""
    root, index = project
    outside = tmp_path_factory.mktemp("outside")
    (root / "olink").symlink_to(outside)
    assert lexical_reach("grep -r x olink", str(root), index) is None
    assert lexical_reach("cat olink/*", str(root), index) is None


def test_a_cd_that_cannot_be_placed_leaves_later_relative_words_unplaced(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, index = project
    assert lexical_reach('cd "$D" && grep -r raw .', str(root), index) is None
    assert lexical_reach(f'cd "$D" && grep -r raw {root}/CLAUDE', str(root), index) == _PATTERNS[0]


def test_the_reach_names_the_root_it_was_read_from(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, index = project
    found = lexical_reach_from("grep -r raw CLAUDE", str(root), index)
    assert found is not None
    assert found.pattern == _PATTERNS[0]
    assert found.root == str(root / "CLAUDE")


def test_an_unsplittable_segment_is_skipped_not_raised(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, index = project
    assert lexical_reach("grep -r 'unclosed CLAUDE", str(root), index) is None
