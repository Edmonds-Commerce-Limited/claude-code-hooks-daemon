"""Whether a repository is a copy of another one, and since when it exists (GitHub #1111)."""

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.repository_copies import (
    exists_since,
    is_copy_of,
    remote_identity,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repository(root: Path, *remotes: str) -> Path:
    """An empty repository with ``remotes``; its git directory."""
    root.mkdir()
    _git(root, "init", "-q")
    for number, url in enumerate(remotes):
        _git(root, "remote", "add", f"r{number}", url)
    return (root / ".git").resolve()


@pytest.mark.parametrize(
    "address",
    [
        "https://git.example.com/o/r.git",
        "https://git.example.com/o/r",
        "https://git.example.com/o/r/",
        "https://GIT.example.com:443/o/r.git",
        "https://user@git.example.com/o/r.git",
        "git@git.example.com:o/r.git",
        "ssh://git@git.example.com:22/o/r.git",
    ],
)
def test_one_repository_has_one_identity(address: str) -> None:
    assert remote_identity(address) == "git.example.com/o/r"


@pytest.mark.parametrize(
    "address",
    ["https://git.example.com/o/other", "https://other.example.com/o/r", "git@git.example.com:x/r"],
)
def test_another_repository_has_another_identity(address: str) -> None:
    assert remote_identity(address) != "git.example.com/o/r"


def test_a_folder_is_no_address(tmp_path: Path) -> None:
    assert remote_identity(str(tmp_path)) is None
    assert remote_identity("../r") is None
    assert remote_identity(f"file://{tmp_path}") is None


def test_the_same_remote_makes_a_copy(tmp_path: Path) -> None:
    home = _repository(tmp_path / "a", "https://git.example.com/o/r.git")
    copy = _repository(tmp_path / "b", "git@git.example.com:o/r.git")
    assert is_copy_of(copy, home)


@pytest.mark.parametrize("form", ["{root}", "{root}/.git", "file://{root}", "../a"])
def test_a_clone_from_the_folder_is_a_copy(tmp_path: Path, form: str) -> None:
    home = _repository(tmp_path / "a")
    copy = _repository(tmp_path / "b", form.format(root=tmp_path / "a"))
    assert is_copy_of(copy, home)


def test_no_remote_and_a_missing_folder_make_no_copy(tmp_path: Path) -> None:
    home = _repository(tmp_path / "a")
    assert not is_copy_of(_repository(tmp_path / "b"), home)
    assert not is_copy_of(_repository(tmp_path / "c", str(tmp_path / "gone")), home)


def test_folders_that_name_each_other_end(tmp_path: Path) -> None:
    home = _repository(tmp_path / "a")
    copy = _repository(tmp_path / "b", str(tmp_path / "c"))
    _repository(tmp_path / "c", str(tmp_path / "b"))
    assert not is_copy_of(copy, home)


def test_the_age_of_a_repository(tmp_path: Path) -> None:
    before = time.time()
    git_dir = _repository(tmp_path / "a")
    after = time.time()
    assert exists_since(git_dir, before)
    assert not exists_since(git_dir, after + 5)


def test_later_work_does_not_make_it_younger(tmp_path: Path) -> None:
    git_dir = _repository(tmp_path / "a")
    made = min(entry.stat().st_ctime for entry in git_dir.iterdir() if entry.is_file())
    time.sleep(0.1)
    _git(tmp_path / "a", "remote", "add", "origin", "https://git.example.com/o/r")
    assert not exists_since(git_dir, made + 0.09)


def test_what_cannot_be_read_has_no_age(tmp_path: Path) -> None:
    assert not exists_since(tmp_path / "gone", 0.0)
