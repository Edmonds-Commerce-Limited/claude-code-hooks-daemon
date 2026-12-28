"""A finished clone goes with its submodules, each judged like the clone itself (GitHub #1135)."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.clone_submodules import submodules
from claude_code_hooks_daemon.core.scratch_clone_removal import (
    CloneSeams,
    judge_clone,
    remove_clone,
)
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.utils.remote_refs import RemoteRefs
from tests.support.git_fixtures import commit_content, run_git
from tests.unit.core.test_scratch_clone_removal import (
    _entry,
    _identity,
    _out,
    _write,
    clone,
    project,
    seams,
)

__all__ = ["clone", "project", "seams"]

_LIB_URL = "https://example.invalid/lib.git"
_DEEP_URL = "https://example.invalid/deep.git"
_ALLOW = ("-c", "protocol.file.allow=always")

Change = Callable[[Path], object]


def _repository(folder: Path) -> Path:
    run_git(folder.parent, "init", "-q", "--initial-branch=main", str(folder))
    _identity(folder)
    commit_content(folder, "base")
    return folder


def _add(outer: Path, source: Path, name: str, url: str) -> Path:
    """Add ``source`` to ``outer`` as the submodule ``name``, with ``url`` as its remote."""
    run_git(outer, *_ALLOW, "submodule", "add", "-q", str(source), name)
    inner = outer / name
    _identity(inner)
    run_git(inner, "remote", "set-url", "origin", url)
    run_git(outer, "commit", "-qm", f"add {name}")
    return inner


@pytest.fixture
def lib(tmp_path: Path) -> Path:
    """The repository the submodule was cloned from."""
    return _repository(tmp_path / "lib")


@pytest.fixture
def held(clone: Path, lib: Path) -> Path:
    """The clone with the clean submodule ``inner``; its own commits are pushed."""
    _add(clone, lib, "inner", _LIB_URL)
    run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")
    return clone


@pytest.fixture
def online(seams: CloneSeams, lib: Path) -> CloneSeams:
    """The submodule's remote answers with what ``lib`` holds now."""

    def listing(_main: Path, url: str) -> RemoteRefs:
        if url != _LIB_URL:
            return RemoteRefs(url, failure="no network in tests")
        lines = _out(lib, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
        return RemoteRefs(url, refs=tuple((ref, sha) for ref, sha in map(str.split, lines)))

    return replace(seams, listing_fn=listing)


def _kept(clone: Path, project: Path, seams: CloneSeams) -> str:
    """The reasons of a removal that must leave everything where it is."""
    before = sorted(clone.parent.rglob("*"))
    verdict = remove_clone(clone, main=project, seams=seams)
    assert not verdict.removable
    assert sorted(clone.parent.rglob("*")) == before
    return "; ".join(verdict.reasons)


def _git(*args: str) -> Change:
    return lambda place: run_git(place / "inner", *args)


def _commit(place: Path) -> None:
    commit_content(place / "inner", "only here")


def _stash(place: Path) -> None:
    (place / "inner" / "tracked.txt").write_text("one\n", encoding="utf-8")
    run_git(place / "inner", "add", "tracked.txt")
    run_git(place / "inner", "stash", "push", "-q")


def _commit_and_drop(place: Path) -> None:
    _commit(place)
    run_git(place / "inner", "checkout", "-q", "--detach", "origin/main")
    run_git(place / "inner", "branch", "-qf", "main", "origin/main")


def _worktree(place: Path) -> None:
    beside = place.parent / "inner-wt"
    run_git(place / "inner", "worktree", "add", "-q", "--detach", str(beside))


def _locked_worktree(place: Path) -> None:
    _worktree(place)
    run_git(place / "inner", "worktree", "lock", str(place.parent / "inner-wt"))


def _change(place: Path) -> None:
    name = _out(place / "inner", "ls-files").splitlines()[0]
    (place / "inner" / name).write_text("changed\n", encoding="utf-8")


class TestACleanSubmodule:
    def test_the_clone_goes_with_it(self, project: Path, held: Path, online: CloneSeams) -> None:
        verdict = remove_clone(held, main=project, seams=online)

        assert verdict.reasons == ()
        assert "the remote origin of its submodule inner" in verdict.holders
        assert list(held.parent.iterdir()) == []

    def test_a_name_with_folders_in_it(
        self, project: Path, clone: Path, lib: Path, online: CloneSeams
    ) -> None:
        _add(clone, lib, "libs/one", _LIB_URL)
        run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")

        assert judge_clone(clone, main=project, seams=online).reasons == ()

    def test_two_of_them_are_both_judged(
        self, project: Path, held: Path, lib: Path, online: CloneSeams
    ) -> None:
        other = _add(held, lib, "other", _LIB_URL)
        run_git(held, "push", "-q", "origin", "HEAD:refs/heads/w")
        assert judge_clone(held, main=project, seams=online).reasons == ()

        commit_content(other, "only here")

        assert "its submodule other: no live branch" in _kept(held, project, online)


class TestWhatASubmoduleHolds:
    @pytest.mark.parametrize(
        ("change", "said"),
        [
            (_commit, "no live branch or tag holds 1 commit(s)"),
            (_stash, "no live branch or tag holds"),
            (_commit_and_drop, "no live branch or tag holds 1 commit(s)"),
            (_git("tag", "-a", "-m", "t", "t"), "the tag t is only there"),
            (_write("inner/new.txt"), "it would lose new.txt"),
            (_worktree, "it has linked worktrees, which are not judged"),
            (_locked_worktree, "it has linked worktrees, which are not judged"),
            (_change, "it would lose "),
            (_write(".git/modules/inner/index.lock"), "its index is locked"),
            (_write(".git/modules/inner/HEAD"), "its git config could not be read"),
            (_write(".git/modules/inner/MERGE_HEAD"), "in progress"),
            (_write(".git/modules/inner/hooks/pre-commit"), "pre-commit"),
            (_write(".git/modules/inner/lfs/objects/aa/bb"), "large file"),
            (_git("config", "core.fsmonitor", "./run"), "core.fsmonitor"),
            (_git("config", "filter.x.clean", "./run"), "filter.x.clean"),
            (_git("config", "include.path", "more"), "include.path"),
            (_git("remote", "remove", "origin"), "it has no remote on another host"),
        ],
    )
    def test_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams, change: Change, said: str
    ) -> None:
        change(held)

        assert f"its submodule inner: {said}" in _kept(held, project, online).replace(
            "its own git config sets ", ""
        ).replace("it has a hook of its own, ", "").replace(
            "a git operation is in progress", "in progress"
        ).replace(
            "it holds large file", "large file"
        )

    def test_a_recorded_commit_no_remote_holds_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        """The clone recorded and pushed it, and both are clean; the commit itself is only there."""
        _commit(held)
        run_git(held, "commit", "-qm", "record it", "inner")
        run_git(held, "push", "-q", "origin", "HEAD:refs/heads/w")
        assert _out(held, "status", "--porcelain") == ""

        assert "its submodule inner: no live branch or tag holds 1 commit(s)" in _kept(
            held, project, online
        )

    def test_an_ignored_file_keeps_everything(
        self, project: Path, held: Path, lib: Path, online: CloneSeams
    ) -> None:
        (held / ".git/modules/inner/info/exclude").write_text("*.log\n", encoding="utf-8")
        (held / "inner" / "a.log").write_text("x\n", encoding="utf-8")

        assert "its submodule inner: it would lose a.log" in _kept(held, project, online)

    @pytest.mark.parametrize("folder", ["inner", ".git/modules/inner"])
    def test_a_process_in_it_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams, folder: str
    ) -> None:
        reading = ProcessCwdReading({7: held / folder}, ())
        busy = replace(online, processes_fn=lambda: reading)

        assert "process 7 works in it" in _kept(held, project, busy)

    def test_a_process_that_cannot_be_read_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        blind = replace(online, processes_fn=lambda: ProcessCwdReading({}, (7,)))

        assert "could not be read" in _kept(held, project, blind)

    def test_a_config_that_cannot_be_read_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        (held / ".git/modules/inner/config").write_text("[broken\n", encoding="utf-8")

        assert "its submodule" in _kept(held, project, online)

    def test_an_index_mark_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        name = _out(held / "inner", "ls-files").splitlines()[0]
        run_git(held / "inner", "update-index", "--assume-unchanged", name)

        assert "its submodule inner: 1 file(s) carry" in _kept(held, project, online)

    def test_a_remote_that_does_not_answer_keeps_everything(
        self, project: Path, held: Path, seams: CloneSeams
    ) -> None:
        assert "its submodule inner: the remote origin could not be read" in _kept(
            held, project, seams
        )

    def test_git_that_used_it_lately_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        soon = online.now_fn()
        os.utime(held / ".git/modules/inner/index", (soon, soon))

        assert "its submodule inner: git wrote to it in the last" in _kept(held, project, online)

    def test_no_program_it_names_is_run(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        mark, script = held.parent / "ran", held.parent / "run.sh"
        script.write_text(f"#!/bin/sh\ntouch '{mark}'\ncat\n", encoding="utf-8")
        script.chmod(0o755)
        run_git(held / "inner", "config", "core.fsmonitor", str(script))

        assert not judge_clone(held, main=project, seams=online).removable
        assert not mark.exists()


class TestWhatTheCloneSaysOfIt:
    def test_another_commit_than_the_recorded_one_keeps_everything_though_it_is_hidden(
        self, project: Path, held: Path, lib: Path, online: CloneSeams
    ) -> None:
        commit_content(lib, "later")
        run_git(held / "inner", *_ALLOW, "fetch", "-q", str(lib), "main")
        run_git(held / "inner", "checkout", "-q", "--detach", "FETCH_HEAD")
        run_git(held, "config", "submodule.inner.ignore", "all")
        assert _out(held, "status", "--porcelain") == ""

        assert "its submodule inner is at another commit than the one recorded" in _kept(
            held, project, online
        )

    def test_a_removed_one_whose_repository_is_left_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        run_git(held, "rm", "-qf", "inner")
        run_git(held, "commit", "-qm", "drop it")
        run_git(held, "push", "-q", "origin", "HEAD:refs/heads/w")

        assert "is not checked out at its place" in _kept(held, project, online)

    def test_a_folder_of_it_behind_a_link_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        moved = held.parent / "elsewhere"
        (held / "inner").rename(moved)
        (held / "inner").symlink_to(moved)

        assert "its submodule inner" in _kept(held, project, online)

    @pytest.mark.parametrize("part", ["pointer", "setting"])
    def test_an_absolute_path_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams, part: str
    ) -> None:
        git_dir = held / ".git/modules/inner"
        if part == "pointer":
            (held / "inner/.git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
        else:
            run_git(held / "inner", "config", "core.worktree", str(held / "inner"))

        assert "by an absolute path" in _kept(held, project, online)

    def test_a_loose_file_among_the_repositories_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams
    ) -> None:
        _write(".git/modules/note.txt")(held)

        assert "note.txt is no submodule's repository" in _kept(held, project, online)

    def test_a_link_among_the_repositories_keeps_everything(
        self, project: Path, held: Path, lib: Path, online: CloneSeams
    ) -> None:
        (held / ".git/modules/linked").symlink_to(lib / ".git")

        assert "linked is no submodule's repository" in _kept(held, project, online)

    def test_one_with_a_repository_folder_of_its_own_keeps_everything(
        self, project: Path, clone: Path, lib: Path, online: CloneSeams
    ) -> None:
        run_git(clone.parent, "clone", "-q", str(lib), str(clone / "inner"))
        run_git(clone, "add", "inner")
        run_git(clone, "commit", "-qm", "record it")
        run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")

        assert "it holds the repository inner, which is not judged" in _kept(clone, project, online)


class TestOneInsideAnother:
    @pytest.fixture
    def nested(self, project: Path, clone: Path, lib: Path, tmp_path: Path) -> Path:
        """``inner`` holds the submodule ``deep``; everything is pushed."""
        deep = _repository(tmp_path / "deep")
        _add(lib, deep, "deep", str(deep))
        inner = _add(clone, lib, "inner", _LIB_URL)
        run_git(clone, *_ALLOW, "submodule", "update", "-q", "--init", "--recursive")
        _identity(inner / "deep")
        run_git(inner / "deep", "remote", "set-url", "origin", _DEEP_URL)
        run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")
        return clone

    @pytest.fixture
    def all_online(self, online: CloneSeams, tmp_path: Path) -> CloneSeams:
        def listing(main: Path, url: str) -> RemoteRefs:
            if url != _DEEP_URL:
                return online.listing_fn(main, url)
            tip = _out(tmp_path / "deep", "rev-parse", "main")
            return RemoteRefs(url, refs=(("refs/heads/main", tip),))

        return replace(online, listing_fn=listing)

    def test_it_goes_too(self, project: Path, nested: Path, all_online: CloneSeams) -> None:
        verdict = remove_clone(nested, main=project, seams=all_online)

        assert verdict.reasons == ()
        assert "the remote origin of its submodule inner/deep" in verdict.holders
        assert not nested.exists()

    def test_a_commit_in_it_keeps_everything(
        self, project: Path, nested: Path, all_online: CloneSeams
    ) -> None:
        commit_content(nested / "inner/deep", "only here")

        assert "its submodule inner/deep: no live branch" in _kept(nested, project, all_online)


class TestARemovalWithOne:
    @pytest.mark.parametrize(
        ("late", "said"),
        [(_commit, "no live branch"), (_write("inner/late.txt"), "late.txt")],
    )
    def test_work_that_arrives_before_the_last_check_puts_it_back(
        self,
        project: Path,
        held: Path,
        online: CloneSeams,
        late: Callable[[Path], None],
        said: str,
    ) -> None:
        verdict = remove_clone(held, main=project, seams=replace(online, before_recheck_fn=late))

        assert said in "; ".join(verdict.reasons)
        assert _out(held / "inner", "rev-parse", "--is-inside-work-tree") == "true"
        assert [p.name for p in held.parent.iterdir()] == ["c"]

    def test_a_linked_worktree_of_the_clone_with_one_keeps_everything(
        self, project: Path, held: Path, online: CloneSeams, lib: Path
    ) -> None:
        tree = held.parent / "wt"
        run_git(held, "worktree", "add", "-q", "--detach", str(tree))
        run_git(held, "config", "submodule.inner.url", str(lib))
        run_git(tree, *_ALLOW, "submodule", "update", "-q", "--init")

        assert "it has a submodule's repository, which is not judged" in _kept(
            held, project, online
        )


class TestWhoBorrowsFromOne:
    @pytest.mark.parametrize("borrower", ["", "modules/inner", "worktrees/tree/modules/inner"])
    def test_keeps_it(
        self,
        project: Path,
        held: Path,
        lib: Path,
        online: CloneSeams,
        borrower: str,
    ) -> None:
        lent = held / ".git/modules/inner/objects"
        place = _entry(project, "other") / "o"
        run_git(project, "clone", "-q", str(project), str(place))
        git_dir = place / ".git" / borrower
        if borrower:
            _identity(place)
            tree = place.parent / "tree"
            run_git(place, "worktree", "add", "-q", "-b", "tree", str(tree))
            _add(tree if "tree" in borrower else place, lib, "inner", _LIB_URL)
        (git_dir / "objects/info/alternates").write_text(f"{lent}\n", encoding="utf-8")

        assert f"{place} borrows its objects" in _kept(held, project, online)


class TestTheListing:
    def test_none_without_the_folder(self, clone: Path) -> None:
        assert submodules(clone / ".git", clone) == ((), ())

    def test_each_with_its_place(self, held: Path) -> None:
        found, strays = submodules(held / ".git", held)

        assert [(one.name, one.place, one.git_dir) for one in found] == [
            ("inner", held / "inner", held / ".git/modules/inner")
        ]
        assert strays == ()

    def test_one_that_names_a_folder_outside_the_clone(self, held: Path) -> None:
        run_git(held / "inner", "config", "core.worktree", "../../../../out")
        (held.parent / "out").mkdir()
        (held.parent / "out/.git").write_text(f"gitdir: ../{held.name}/.git/modules/inner\n")

        found, _strays = submodules(held / ".git", held)

        assert found[0].problem(held) == "lies outside the clone or behind a link"
