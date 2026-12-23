"""What a command's operands reach, placed lexically and looked up in the index (GitHub #994).

When a guard's full evaluation stops on time or size it warns, but a reach the in-memory
index can answer without walking the filesystem is not an unknown: a glob, a recursive
search or a tree copy that the index knows reaches a protected file is still a finding.
The operands are placed from the hook's working directory, following only a literal
``cd``; a word that cannot be placed (an expansion) is skipped, so it stays a warning.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils.lexical_reach import lexical_reach, lexical_reach_from
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex
from tests.indexed_project import index_project

_PATTERNS = ("*-opus-security-DETAIL*",)
_PLAN = "CLAUDE/Plan/00001-topic"
_ARTEFACT = f"{_PLAN}/topic-opus-security-DETAIL.md"


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[tuple[Path, ProtectedFileIndex]]:
    protected_file_index.reset_index_cache()
    (tmp_path / _PLAN).mkdir(parents=True)
    (tmp_path / _ARTEFACT).write_text("raw")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "notes.txt").write_text("needle")
    index = index_project(tmp_path, _PATTERNS)
    yield tmp_path, index
    protected_file_index.reset_index_cache()


def _reach(
    project: tuple[Path, ProtectedFileIndex], command: str, *, program_operands: bool = False
) -> str | None:
    root, index = project
    return lexical_reach(command, str(root), index, program_operands=program_operands)


@pytest.mark.parametrize(
    "command",
    [
        "grep -R raw CLAUDE/Plan",
        "grep -r raw .",
        "grep -rn raw",
        "rg raw",
        "cat CLAUDE/Plan/00001-topic/*",
        "grep -r raw CLAUDE/*",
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
        "(grep -r raw CLAUDE/Plan)",
        "{ grep -r raw CLAUDE/Plan; }",
        "! grep -r raw CLAUDE",
    ],
)
def test_a_reach_the_index_answers_is_found(
    project: tuple[Path, ProtectedFileIndex], command: str
) -> None:
    assert _reach(project, command) == _PATTERNS[0]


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
        # `find` lists names and reads no file; the full evaluation allows it (#994 review).
        "find . -type f",
        "find CLAUDE -name '*'",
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
    assert _reach(project, command) is None
    assert _reach(project, command, program_operands=True) is None


@pytest.mark.parametrize(
    "command",
    [
        "bash scripts/run.sh CLAUDE/Plan",
        "bin/tool CLAUDE/Plan",
        "python3 tools/x.py CLAUDE/Plan",
        "source tools/env.sh CLAUDE",
    ],
)
def test_a_script_runs_operands_are_judged_only_where_the_guard_reads_them(
    project: tuple[Path, ProtectedFileIndex], command: str
) -> None:
    """GitHub #911 reads a run's operands in the quarantine guard, not the secret guard."""
    assert _reach(project, command, program_operands=True) == _PATTERNS[0]
    assert _reach(project, command, program_operands=False) is None


@pytest.mark.parametrize(
    "command",
    [
        "python3 -m pytest CLAUDE/Plan",
        "python3 -Im pytest CLAUDE",
        "python3 -c 'print(1)' CLAUDE/Plan",
        "bash -c 'echo hi' CLAUDE",
        "node -e '1' CLAUDE",
    ],
)
def test_a_module_run_or_inline_body_is_no_script_run(
    project: tuple[Path, ProtectedFileIndex], command: str
) -> None:
    """The full evaluation's own rule (#911): these hand their operands to no script."""
    assert _reach(project, command, program_operands=True) is None


def test_a_link_out_of_the_project_is_an_unknown_not_a_reach(
    project: tuple[Path, ProtectedFileIndex], tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The index never listed what lies past a link out, so it is left to the advisory."""
    root, _index = project
    outside = tmp_path_factory.mktemp("outside")
    (root / "olink").symlink_to(outside)
    assert _reach(project, "grep -r x olink") is None
    assert _reach(project, "cat olink/*") is None


def test_a_cd_that_cannot_be_placed_leaves_later_relative_words_unplaced(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, _index = project
    assert _reach(project, 'cd "$D" && grep -r raw .') is None
    assert _reach(project, f'cd "$D" && grep -r raw {root}/CLAUDE') == _PATTERNS[0]


def test_the_reach_names_the_root_it_was_read_from(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, index = project
    found = lexical_reach_from("grep -r raw CLAUDE", str(root), index, program_operands=False)
    assert found is not None
    assert found.pattern == _PATTERNS[0]
    assert found.root == str(root / "CLAUDE")


def test_an_unsplittable_segment_is_skipped_not_raised(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    assert _reach(project, "grep -r 'unclosed CLAUDE") is None


def test_the_body_of_a_shell_c_is_read_as_commands(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    root, _index = project
    assert _reach(project, "bash -c 'grep -r raw CLAUDE'") == _PATTERNS[0]
    assert _reach(project, f'sh -c "cd {root}/CLAUDE && grep -R raw Plan"') == _PATTERNS[0]
    assert _reach(project, "bash -c \"bash -c 'grep -r raw CLAUDE'\"") == _PATTERNS[0]
    assert _reach(project, "bash -c 'grep -r raw sub'") is None


def test_a_cd_inside_a_shell_c_body_moves_only_that_shell(
    project: tuple[Path, ProtectedFileIndex],
) -> None:
    assert _reach(project, "bash -c 'cd sub' && grep -r raw sub") is None
    assert _reach(project, "bash -c 'cd sub' && grep -r raw ../CLAUDE") is None
