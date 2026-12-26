"""A finished clone anywhere in the project goes together with its linked worktrees (GitHub #1135)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.clone_worktrees import LinkedTree
from claude_code_hooks_daemon.core.scratch_clone_removal import (
    CloneSeams,
    NotAClonePathError,
    judge_clone,
    remove_clone,
)
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from tests.support.git_fixtures import commit_content, run_git
from tests.unit.core.test_scratch_clone_removal import (
    _age,
    _entry,
    _identity,
    _out,
    clone,
    project,
    seams,
)

__all__ = ["clone", "project", "seams"]

Change = Callable[[Path], object]


@pytest.fixture
def place(project: Path) -> Path:
    """A clean clone in the project, outside scratch, three days old."""
    place = project / "vendor" / "tool"
    place.parent.mkdir()
    run_git(project, "clone", "-q", str(project), str(place))
    _identity(place)
    _age(place, 3)
    return place


@pytest.fixture
def today(seams: CloneSeams) -> CloneSeams:
    return replace(seams, now_fn=time.time)


@pytest.fixture
def trees(place: Path) -> tuple[Path, Path]:
    """Two finished worktrees of the clone: one beside it, one in an ignored folder of it."""
    beside, within = place.parent / "wt-a", place / "untracked" / "worktrees" / "wt-b"
    run_git(place, "worktree", "add", "-q", "-b", "a", str(beside))
    run_git(place, "worktree", "add", "-q", "--detach", str(within))
    for old in (beside, place):
        _age(old, 3)
    return beside, within


def _kept(place: Path, project: Path, seams: CloneSeams) -> str:
    """The reasons of a removal that must leave everything where it is."""
    before = sorted(place.parent.rglob("*"))
    verdict = remove_clone(place, main=project, seams=seams)
    assert not verdict.removable
    assert sorted(place.parent.rglob("*")) == before
    return "; ".join(verdict.reasons)


class TestAClonePlacedElsewhereInTheProject:
    def test_it_goes_once_quiet_and_held(
        self, project: Path, place: Path, today: CloneSeams
    ) -> None:
        assert remove_clone(place, main=project, seams=today).reasons == ()
        assert list(place.parent.iterdir()) == []

    def test_a_file_written_lately_keeps_it(
        self, project: Path, place: Path, today: CloneSeams
    ) -> None:
        (place / "new.log").write_text("x", encoding="utf-8")
        with pytest.raises(NotAClonePathError, match="written to in the last"):
            remove_clone(place, main=project, seams=today)

    def test_an_unpushed_commit_keeps_it(
        self, project: Path, place: Path, today: CloneSeams
    ) -> None:
        commit_content(place, "work")
        _age(place, 3)
        assert "1 commit" in _kept(place, project, today)

    @pytest.mark.parametrize(
        "where", [".claude/hooks-daemon", ".git/inner", "sub/.claude/hooks-daemon"]
    )
    def test_the_installed_daemon_and_the_git_folder_are_out_of_reach(
        self, project: Path, today: CloneSeams, where: str
    ) -> None:
        inner = project / where
        inner.parent.mkdir(parents=True, exist_ok=True)
        run_git(project, "clone", "-q", str(project), str(inner))
        _age(inner, 3)
        with pytest.raises(NotAClonePathError, match="is not judged"):
            judge_clone(inner, main=project, seams=today)

    def test_a_folder_the_project_tracks_is_out_of_reach(
        self, project: Path, place: Path, today: CloneSeams
    ) -> None:
        run_git(project, "add", "vendor/tool")
        with pytest.raises(NotAClonePathError, match="tracked by"):
            judge_clone(place, main=project, seams=today)

    def test_a_folder_counts_as_tracked_when_git_cannot_tell(
        self, project: Path, place: Path, today: CloneSeams
    ) -> None:
        (project / ".git" / "index").write_bytes(b"not an index")
        with pytest.raises(NotAClonePathError, match="tracked by"):
            judge_clone(place, main=project, seams=today)


class TestItsWorktrees:
    def test_a_clean_clone_with_two_worktrees_goes_whole(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        verdict = judge_clone(place, main=project, seams=today)
        assert verdict.reasons == ()
        assert set(verdict.worktrees) == set(trees)

        removed = remove_clone(place, main=project, seams=today)
        assert removed.reasons == ()
        assert set(removed.worktrees) == set(trees)
        assert list(place.parent.iterdir()) == []

    def test_in_scratch_it_is_the_same(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        beside = clone.parent / "w"
        run_git(clone, "worktree", "add", "-q", "--detach", str(beside))
        assert remove_clone(clone, main=project, seams=seams).reasons == ()
        assert list(clone.parent.iterdir()) == []

    def test_a_worktree_of_the_project_beside_it_is_left_alone(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        outer = place.parent / "outer"
        run_git(project, "worktree", "add", "-q", "--detach", str(outer))
        assert remove_clone(place, main=project, seams=today).removable
        assert [path.name for path in place.parent.iterdir()] == ["outer"]
        assert _out(outer, "status", "--porcelain") == ""

    @pytest.mark.parametrize("which", [0, 1])
    @pytest.mark.parametrize(
        ("change", "named"),
        [
            (lambda tree: commit_content(tree, "work"), "1 commit"),
            (lambda tree: (tree / "new.txt").write_text("x", encoding="utf-8"), "new.txt"),
            (lambda tree: (tree / "kept.log").write_text("x", encoding="utf-8"), "kept.log"),
            (lambda tree: run_git(tree, "init", "-q", "inner.log"), "inner.log"),
            (lambda tree: (tree / ".gitignore").write_text("", encoding="utf-8"), ".gitignore"),
            (lambda tree: run_git(tree, "worktree", "lock", str(tree)), "locked"),
        ],
    )
    def test_anything_of_value_in_one_keeps_everything(
        self,
        project: Path,
        place: Path,
        trees: tuple[Path, Path],
        today: CloneSeams,
        which: int,
        change: Change,
        named: str,
    ) -> None:
        change(trees[which])
        _age(trees[0], 3)
        _age(place, 3)
        said = _kept(place, project, today)
        assert named in said

    def test_a_stash_keeps_everything(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        (trees[0] / ".gitignore").write_text("untracked/\n", encoding="utf-8")
        run_git(trees[0], "stash", "push", "-q")
        _age(trees[0], 3)
        _age(place, 3)
        assert "commit(s)" in _kept(place, project, today)

    def test_a_commit_only_the_history_of_a_worktree_knows_keeps_everything(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        commit_content(trees[1], "left behind")
        run_git(trees[1], "checkout", "-q", "--detach", "main")
        _age(place, 3)
        assert "1 commit" in _kept(place, project, today)

    def test_a_process_in_one_keeps_everything(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        busy = replace(today, processes_fn=lambda: ProcessCwdReading({7: trees[0]}, ()))
        assert "process 7" in _kept(place, project, busy)

    def test_a_worktree_written_to_lately_keeps_everything(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        trees[0].touch()
        assert "hours" in _kept(place, project, today)

    def test_one_outside_the_project_keeps_everything(
        self, project: Path, place: Path, today: CloneSeams, tmp_path: Path
    ) -> None:
        run_git(place, "worktree", "add", "-q", "--detach", str(tmp_path / "far"))
        _age(tmp_path / "far", 3)
        _age(place, 3)
        assert "outside the project" in _kept(place, project, today)

    def test_one_whose_folder_is_gone_keeps_everything(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        trees[0].rename(place.parent / "moved")
        assert "worktree prune" in _kept(place, project, today)

    @pytest.mark.parametrize("name", ["late.txt", "late.log"])
    @pytest.mark.parametrize("seam", ["before_worktree_fn", "before_recheck_fn"])
    def test_a_file_that_arrives_after_the_verdict_puts_everything_back(
        self,
        project: Path,
        place: Path,
        trees: tuple[Path, Path],
        today: CloneSeams,
        name: str,
        seam: str,
    ) -> None:
        def write(_moved: Path) -> None:
            [aside] = place.parent.glob("wt-a.removing-*")
            (aside / name).write_text("x", encoding="utf-8")

        before = {record: record.read_bytes() for record in _records(place)}
        late = replace(today, **{seam: write})
        verdict = remove_clone(place, main=project, seams=late)
        assert not verdict.removable
        assert (trees[0] / name).is_file()
        assert sorted(path.name for path in place.parent.iterdir()) == ["tool", "wt-a"]
        assert {record: record.read_bytes() for record in _records(place)} == before
        assert _out(trees[1], "status", "--porcelain") == ""

    def test_a_worktree_added_after_the_verdict_puts_everything_back(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        def add(_moved: Path) -> None:
            if not (place.parent / "third").exists():
                run_git(place, "worktree", "add", "-q", "--detach", str(place.parent / "third"))

        verdict = remove_clone(place, main=project, seams=replace(today, before_worktree_fn=add))
        assert not verdict.removable
        assert all(path.is_dir() for path in (place, *trees, place.parent / "third"))


class TestAnOldPathTakenMeanwhile:
    """What cannot go back is named with where it lies; the rest still goes back."""

    def test_of_a_worktree(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        def take(moved: Path) -> None:
            trees[0].write_text("taken", encoding="utf-8")
            (moved / "late.txt").write_text("x", encoding="utf-8")

        verdict = remove_clone(place, main=project, seams=replace(today, before_recheck_fn=take))
        [aside] = place.parent.glob("wt-a.removing-*")
        assert f"{trees[0]} could not be put back and now lies at {aside}" in verdict.reasons
        assert _out(trees[1], "status", "--porcelain") == ""
        assert _out(aside, "status", "--porcelain") == ""
        assert str(aside) in _out(place, "worktree", "list")

    def test_of_the_clone(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        def take(moved: Path) -> None:
            place.write_text("taken", encoding="utf-8")
            (moved / "late.txt").write_text("x", encoding="utf-8")

        verdict = remove_clone(place, main=project, seams=replace(today, before_recheck_fn=take))
        [aside] = place.parent.glob("tool.removing-*")
        [stray] = [reason for reason in verdict.reasons if "could not be put back" in reason]
        assert f"now lies at {aside}" in stray
        assert "git worktree repair" in stray
        assert sorted(path.name for path in place.parent.iterdir()) == ["tool", aside.name, "wt-a"]
        run_git(aside, "worktree", "repair")
        within = aside / "untracked" / "worktrees" / "wt-b"
        for tree in (trees[0], within):
            assert _out(tree, "status", "--porcelain") == ""

    def test_an_error_names_it_too(
        self, project: Path, place: Path, trees: tuple[Path, Path], today: CloneSeams
    ) -> None:
        def fail(_moved: Path) -> None:
            trees[0].write_text("taken", encoding="utf-8")
            raise PermissionError("no")

        with pytest.raises(OSError, match=r"no; .*wt-a could not be put back") as caught:
            remove_clone(place, main=project, seams=replace(today, before_recheck_fn=fail))
        assert isinstance(caught.value.__cause__, PermissionError)
        assert place.is_dir()
        assert trees[1].is_dir()


def _records(place: Path) -> list[Path]:
    return sorted((place / ".git" / "worktrees").glob("*/gitdir"))


class TestAWorktreeInScratch:
    @pytest.fixture
    def beside(self, clone: Path) -> Path:
        beside = clone.parent / "w"
        run_git(clone, "worktree", "add", "-q", "--detach", str(beside))
        return beside

    def test_a_commit_made_after_the_verdict_puts_everything_back(
        self, project: Path, clone: Path, beside: Path, seams: CloneSeams
    ) -> None:
        def commit(moved: Path) -> None:
            run_git(moved, "commit", "-q", "--allow-empty", "-m", "late")

        late = replace(seams, before_worktree_fn=commit)
        verdict = remove_clone(clone, main=project, seams=late)
        assert "1 commit" in "; ".join(verdict.reasons)
        assert _out(beside, "log", "-1", "--format=%s") == "late"

    def test_a_commit_made_before_the_last_check_puts_everything_back(
        self, project: Path, clone: Path, beside: Path, seams: CloneSeams
    ) -> None:
        def commit(moved: Path) -> None:
            [admin] = (moved / ".git" / "worktrees").iterdir()
            tree = _out(moved, "rev-parse", "HEAD^{tree}")
            late = _out(moved, "commit-tree", "-m", "late", tree)
            (admin / "HEAD").write_text(f"{late}\n", encoding="utf-8")

        late = replace(seams, before_recheck_fn=commit)
        verdict = remove_clone(clone, main=project, seams=late)
        assert "1 commit" in "; ".join(verdict.reasons)
        assert _out(beside, "log", "-1", "--format=%s") == "late"

    def test_git_that_used_the_worktree_lately_keeps_everything(
        self, project: Path, clone: Path, beside: Path, seams: CloneSeams
    ) -> None:
        for old in (clone, beside):
            _age(old, 3)
        now = replace(seams, now_fn=time.time)
        assert judge_clone(clone, main=project, seams=now).reasons == ()
        [admin] = (clone / ".git" / "worktrees").iterdir()
        (admin / "HEAD").touch()
        assert "git wrote to it in the last" in _kept(clone, project, now)

    def test_a_ref_of_its_own_keeps_everything(
        self, project: Path, clone: Path, beside: Path, seams: CloneSeams
    ) -> None:
        run_git(beside, "update-ref", "refs/worktree/mine", "HEAD")
        assert "refs of its own" in _kept(clone, project, seams)


def test_an_entry_of_its_own_in_scratch_can_be_the_worktree(
    project: Path, clone: Path, seams: CloneSeams
) -> None:
    session = "11111111-1111-1111-1111-111111111111"
    tree = _entry(project, f"s-20260101-{session}") / "w"
    run_git(clone, "worktree", "add", "-q", "--detach", str(tree))
    live = replace(seams, live_sessions_fn=lambda: frozenset({session}))
    assert "session" in _kept(clone, project, live)


@pytest.mark.parametrize(("name", "inside"), [("tree", True), (".", False)])
def test_the_project_folder_itself_is_never_a_worktree_to_remove(
    tmp_path: Path, name: str, inside: bool
) -> None:
    place, admin = (tmp_path / "p" / name).resolve(), tmp_path / "admin"
    place.mkdir(parents=True)
    admin.mkdir()
    (place / ".git").write_text(f"gitdir: {admin}\n")
    problem = LinkedTree(place=place, admin=admin).problem(tmp_path / "p")
    assert problem == (None if inside else "lies outside the project or behind a link")
