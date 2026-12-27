"""``worktree-reap --whole`` says where the ignored files are that go with a worktree (GitHub #807).

The dry run and the removal give their number and their folders, and the removal says it before
anything is moved or deleted. A file itself is never named.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    write,
)

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_CACHES = (".ansible", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "node_modules")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_environment(monkeypatch, tmp_path)
    repo = make_repo(tmp_path)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    names = (*(f"{name}/" for name in _CACHES), "local.cfg", "__pycache__/")
    write(exclude, "".join(f"{name}\n" for name in (*names, "untracked/")))
    return repo


@pytest.fixture
def worktree(repo: Path) -> Path:
    return add_done_worktree(repo)


def _out(repo: Path, capsys: pytest.CaptureFixture[str], *, reap: bool) -> str:
    capsys.readouterr()
    run_reap(repo, reap=reap)
    return capsys.readouterr().out


@pytest.mark.parametrize(
    ("reap", "said"),
    [(False, "4 ignored files would go"), (True, "4 ignored files removed")],
    ids=["dry-run", "reap"],
)
def test_the_line_gives_the_number_in_each_folder(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str], reap: bool, said: str
) -> None:
    write(worktree / "local.cfg", "x\n")
    write(worktree / "pkg" / "__pycache__" / "m.pyc", "x\n")
    write(worktree / ".ruff_cache" / "a", "x\n")
    write(worktree / ".ruff_cache" / "b", "x\n")

    line = line_for(_out(repo, capsys, reap=reap))

    folders = "(1 in its top folder, 1 in pkg/, 2 in .ruff_cache/)"
    assert f"{said} with the worktree {folders}" in line, line
    assert "local.cfg" not in line
    assert worktree.is_dir() is not reap


def test_a_removal_says_it_before_anything_is_moved_or_deleted(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(worktree / "local.cfg", "x\n")
    write(worktree / "untracked" / "scratch" / "n.log", "x\n")
    said: list[str] = []

    def before_reread(path: Path) -> None:
        said.append(capsys.readouterr().out)
        assert (path / "local.cfg").is_file()

    run_reap(repo, before_reread=before_reread)

    assert len(said) == 1
    line = line_for(said[0])
    assert line == f"REMOVING {NAME}: 1 ignored file goes with the worktree (1 in its top folder)"
    assert not worktree.exists()


def test_the_folders_with_the_most_files_are_the_ones_left_out(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for count, folder in enumerate(_CACHES, start=1):
        for number in range(count):
            write(worktree / folder / f"f{number}", "x\n")
    write(worktree / "local.cfg", "x\n")

    line = line_for(_out(repo, capsys, reap=False))

    assert "22 ignored files would go with the worktree (1 in its top folder, " in line, line
    assert "4 in .ruff_cache/, and 11 in 2 more folders)" in line, line


def test_a_worktree_without_ignored_files_has_no_folders_and_no_line_ahead(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _out(repo, capsys, reap=True)

    assert "0 ignored files removed with the worktree;" in line_for(out), out
    assert "REMOVING" not in out
    assert not worktree.exists()


def test_a_folder_name_that_does_not_print_is_escaped(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(worktree / "a\nREAPED x" / "__pycache__" / "m.pyc", "x\n")

    out = _out(repo, capsys, reap=False)

    assert "1 in 'a\\nREAPED x/'" in line_for(out), out
