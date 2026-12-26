"""What git itself does on ``git checkout --detach``: without a force option it keeps every
changed file, and it takes no path. The guard's answer rests on this, so real git proves it."""

import os
import subprocess
from pathlib import Path

import pytest

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
_MINE = "my unsaved work\n"


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_IDENTITY, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )


def _git(cwd: Path, *args: str) -> None:
    done = _run(cwd, *args)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`f.txt` differs between `old` and `main`, `same.txt` does not; `new.txt` is on main only."""
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    (root / "same.txt").write_text("same\n")
    (root / "f.txt").write_text("one\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "one")
    _git(root, "branch", "old")
    (root / "f.txt").write_text("two\n")
    (root / "new.txt").write_text("new\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "two")
    return root


@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
@pytest.mark.parametrize("name", ["f.txt", "same.txt"])
@pytest.mark.parametrize(
    "words",
    [
        ("--detach", "old"),
        ("old", "--detach"),
        ("-q", "--detach", "old"),
        ("--detach",),
        ("--detach", "f.txt"),
        ("--detach", "."),
        ("--detach", "--", "f.txt"),
        ("--detach", "old", "--", "f.txt"),
        ("--detach", "old", "f.txt"),
        ("old", "--detach", "--", "."),
    ],
    ids=" ".join,
)
def test_a_changed_file_is_kept(
    repo: Path, words: tuple[str, ...], name: str, staged: bool
) -> None:
    (repo / name).write_text(_MINE)
    if staged:
        _git(repo, "add", name)
    _run(repo, "checkout", *words)
    assert (repo / name).read_text() == _MINE


def test_an_untracked_file_is_kept(repo: Path) -> None:
    _git(repo, "checkout", "-q", "--detach", "old")
    (repo / "new.txt").write_text(_MINE)
    done = _run(repo, "checkout", "--detach", "main")
    assert done.returncode != 0
    assert (repo / "new.txt").read_text() == _MINE


@pytest.mark.parametrize("force", ["-f", "--force", "--forc"])
def test_a_force_option_does_lose_it(repo: Path, force: str) -> None:
    (repo / "f.txt").write_text(_MINE)
    _git(repo, "checkout", force, "--detach", "old")
    assert (repo / "f.txt").read_text() == "one\n"


def test_without_detach_a_path_does_lose_it(repo: Path) -> None:
    (repo / "f.txt").write_text(_MINE)
    _git(repo, "checkout", "old", "--", "f.txt")
    assert (repo / "f.txt").read_text() == "one\n"
