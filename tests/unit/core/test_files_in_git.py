"""Which files of a folder git already holds, by content, with no protected file opened (GitHub #1139)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.files_in_git import FileState, Held, files_in_git
from claude_code_hooks_daemon.utils.git_repo import run_git as git_output
from tests.support.git_fixtures import run_git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone whose remote holds ``kept.txt`` and whose own branch adds ``local.txt``."""
    source = tmp_path / "source"
    source.mkdir()
    run_git(source, "init", "-q", "-b", "main")
    _identity(source)
    _commit(source, "docs/kept.txt", "kept\n")
    clone = tmp_path / "clone"
    run_git(tmp_path, "clone", "-q", str(source), str(clone))
    _identity(clone)
    _commit(clone, "local.txt", "local\n")
    return clone


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "folder"
    folder.mkdir()
    return folder


def _identity(repo: Path) -> None:
    run_git(repo, "config", "user.name", "t")
    run_git(repo, "config", "user.email", "t@example.invalid")


def _commit(repo: Path, name: str, content: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    run_git(repo, "add", name)
    run_git(repo, "commit", "-q", "-m", name)


def _open(_path: Path) -> bool:
    return False


def _one(folder: Path, repo: Path) -> FileState:
    [state] = files_in_git([folder], repo=repo, protected_fn=_open)
    return state


def test_a_renamed_copy_is_found_on_the_remote(repo: Path, folder: Path) -> None:
    (folder / "other-name.txt").write_text("kept\n", encoding="utf-8")
    state = _one(folder, repo)
    commit = git_output(repo, "rev-parse", "origin/main").stdout.strip()
    assert (state.held, state.commit, state.known_as) == (Held.REMOTE, commit, "docs/kept.txt")


def test_a_file_the_remote_deleted_again_is_still_held(repo: Path, folder: Path) -> None:
    source = repo.parent / "source"
    run_git(source, "rm", "-q", "docs/kept.txt")
    run_git(source, "commit", "-q", "-m", "gone")
    run_git(repo, "fetch", "-q")
    (folder / "a").write_text("kept\n", encoding="utf-8")
    assert _one(folder, repo).held is Held.REMOTE


def test_one_only_a_local_branch_holds_is_named_so(repo: Path, folder: Path) -> None:
    (folder / "a").write_text("local\n", encoding="utf-8")
    state = _one(folder, repo)
    assert (state.held, state.known_as) == (Held.LOCAL, "local.txt")


def test_one_a_local_tag_holds_is_local(repo: Path, folder: Path) -> None:
    run_git(repo, "checkout", "-q", "--detach")
    _commit(repo, "tagged.txt", "tagged\n")
    run_git(repo, "tag", "t1")
    run_git(repo, "checkout", "-q", "main")
    (folder / "a").write_text("tagged\n", encoding="utf-8")
    assert _one(folder, repo).held is Held.LOCAL


def test_an_object_no_ref_reaches_does_not_count(repo: Path, folder: Path) -> None:
    file = folder / "a"
    file.write_text("loose\n", encoding="utf-8")
    run_git(repo, "hash-object", "-w", str(file))
    assert _one(folder, repo).held is Held.NOWHERE


def test_one_a_merge_alone_brought_in_is_found(repo: Path, folder: Path) -> None:
    run_git(repo, "checkout", "-q", "-b", "side", "origin/main")
    _commit(repo, "side.txt", "side\n")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    (repo / "by-merge.txt").write_text("merge\n", encoding="utf-8")
    run_git(repo, "add", "by-merge.txt")
    run_git(repo, "commit", "-q", "-m", "merge")
    (folder / "a").write_text("merge\n", encoding="utf-8")
    assert _one(folder, repo).held is Held.LOCAL


def test_a_protected_file_is_listed_and_never_opened(repo: Path, folder: Path) -> None:
    shut = folder / "shut.txt"
    shut.write_text("kept\n", encoding="utf-8")
    (folder / "z").write_text("kept\n", encoding="utf-8")
    seen: list[Path] = []

    def reader(path: Path) -> bytes:
        seen.append(path)
        return path.read_bytes()

    states = files_in_git(
        [folder], repo=repo, protected_fn=lambda path: path.name == "shut.txt", read_fn=reader
    )
    assert [state.held for state in states] == [Held.UNCHECKED, Held.REMOTE]
    assert "protected" in states[0].note
    assert seen == [folder / "z"]


def test_a_link_and_an_inner_repository_are_not_looked_into(repo: Path, folder: Path) -> None:
    (folder / "link").symlink_to(repo / "local.txt")
    (folder / "linked").symlink_to(repo, target_is_directory=True)
    inner = folder / "inner"
    inner.mkdir()
    run_git(inner, "init", "-q")
    (inner / "a").write_text("kept\n", encoding="utf-8")
    states = files_in_git([folder], repo=repo, protected_fn=_open)
    by_name = {str(state.path.relative_to(folder)): state for state in states}
    assert set(by_name) == {"link", "linked", "inner/.git", "inner/a"}
    assert by_name["inner/a"].held is Held.REMOTE
    assert "a link" in by_name["link"].note
    assert "a link" in by_name["linked"].note
    assert "repository" in by_name["inner/.git"].note


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_one_that_cannot_be_read_does_not_stop_the_others(repo: Path, folder: Path) -> None:
    (folder / "a").write_text("kept\n", encoding="utf-8")
    (folder / "a").chmod(0)
    (folder / "b").write_text("kept\n", encoding="utf-8")
    states = files_in_git([folder], repo=repo, protected_fn=_open)
    assert [state.held for state in states] == [Held.UNCHECKED, Held.REMOTE]


def test_a_failed_read_does_not_stop_the_others(repo: Path, folder: Path) -> None:
    for name in ("a", "b"):
        (folder / name).write_text("kept\n", encoding="utf-8")

    def reader(path: Path) -> bytes:
        if path.name == "a":
            raise PermissionError("no")
        return path.read_bytes()

    states = files_in_git([folder], repo=repo, protected_fn=_open, read_fn=reader)
    assert [state.held for state in states] == [Held.UNCHECKED, Held.REMOTE]
    assert "PermissionError" in states[0].note


def test_a_name_git_would_quote_is_found(repo: Path, folder: Path) -> None:
    _commit(repo, "tab\tand ü.txt", "odd\n")
    (folder / "a").write_text("odd\n", encoding="utf-8")
    assert _one(folder, repo).known_as == "tab\tand ü.txt"


def test_a_folder_that_is_no_folder_is_refused(repo: Path, folder: Path) -> None:
    with pytest.raises(NotADirectoryError):
        files_in_git([folder / "missing"], repo=repo, protected_fn=_open)


def test_a_history_that_cannot_be_read_is_an_error(tmp_path: Path, folder: Path) -> None:
    (folder / "a").write_text("kept\n", encoding="utf-8")
    with pytest.raises(OSError, match="history"):
        files_in_git([folder], repo=tmp_path / "no-repo", protected_fn=_open)
