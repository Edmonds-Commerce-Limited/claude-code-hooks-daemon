"""Removing one old clone in scratch by name, only when nothing exists there alone (GitHub #1113)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_clone_removal
from claude_code_hooks_daemon.core.scratch_clone_removal import (
    CloneSeams,
    NotAClonePathError,
    judge_clone,
    remove_clone,
)
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.pre_push_guard import install_pre_push_hook
from claude_code_hooks_daemon.utils.remote_refs import RemoteRefs
from tests.support.git_fixtures import commit_content, git_setup_timeout, run_git

_DAY = 86_400
_URL = "https://example.invalid/r.git"
_SESSION = "11111111-1111-1111-1111-111111111111"


def _out(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _identity(repo: Path) -> None:
    run_git(repo, "config", "user.email", "t@example.invalid")
    run_git(repo, "config", "user.name", "Tester")
    run_git(repo, "config", "commit.gpgsign", "false")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The main checkout, one commit on ``main``."""
    project = tmp_path / "project"
    run_git(tmp_path, "init", "-q", "--initial-branch=main", str(project))
    _identity(project)
    (project / ".gitignore").write_text("untracked/\n*.log\n", encoding="utf-8")
    run_git(project, "add", ".gitignore")
    run_git(project, "commit", "-qm", "base")
    return project


def _entry(project: Path, name: str = "try", *, days: int = 3, folder: str = "ttl-24h") -> Path:
    entry = project / "untracked" / "scratch" / folder / f"{int(time.time()) - days * _DAY}-{name}"
    entry.mkdir(parents=True)
    return entry


@pytest.fixture
def clone(project: Path) -> Path:
    """A clean clone of the main checkout in an expired entry."""
    place = _entry(project) / "c"
    run_git(project, "clone", "-q", str(project), str(place))
    _identity(place)
    return place


@pytest.fixture
def seams() -> CloneSeams:
    """A day later, no process anywhere, no network."""
    return CloneSeams(
        now_fn=lambda: time.time() + _DAY,
        processes_fn=lambda: ProcessCwdReading({}, ()),
        listing_fn=lambda _repo, url: RemoteRefs(url, failure="no network in tests"),
        mounts_fn=tuple,
    )


def _reasons(clone: Path, project: Path, seams: CloneSeams) -> str:
    verdict = judge_clone(clone, main=project, seams=seams)
    assert verdict.removable is not bool(verdict.reasons)
    return "; ".join(verdict.reasons)


class TestAClonePathIsNamedExactly:
    @pytest.mark.parametrize("where", ["project", "outside", "young", "missing", "plain", "link"])
    def test_anything_else_is_an_error(
        self, project: Path, clone: Path, seams: CloneSeams, tmp_path: Path, where: str
    ) -> None:
        young = _entry(project, "new", days=-1)
        places = {
            "project": project,
            "outside": tmp_path / "elsewhere",
            "young": young / "c",
            "missing": clone.parent / "nothing",
            "plain": clone.parent / "plain",
            "link": clone.parent / "link",
        }
        run_git(project, "clone", "-q", str(project), str(places["outside"]))
        run_git(project, "clone", "-q", str(project), str(places["young"]))
        places["plain"].mkdir()
        places["link"].symlink_to(clone)

        with pytest.raises(NotAClonePathError):
            judge_clone(places[where], main=project, seams=seams)

    def test_a_folder_that_holds_a_clone_names_it(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        with pytest.raises(NotAClonePathError) as refused:
            judge_clone(clone.parent, main=project, seams=seams)

        assert f"{clone} in it is one" in str(refused.value)

    def test_a_link_on_the_way_is_an_error(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        (clone.parent / "via").symlink_to(clone.parent)

        with pytest.raises(NotAClonePathError):
            judge_clone(clone.parent / "via" / "c", main=project, seams=seams)


def _age(clone: Path, days: int) -> None:
    """Make everything in ``clone`` ``days`` old."""
    then = time.time() - days * _DAY
    for path in (clone, *clone.rglob("*")):
        os.utime(path, (then, then), follow_symlinks=False)


class TestACloneDirectlyInScratch:
    """An entry from before the time-limit folders, whose name holds no time."""

    @pytest.fixture
    def old(self, project: Path) -> Path:
        place = project / "untracked" / "scratch" / "old"
        place.parent.mkdir(parents=True, exist_ok=True)
        run_git(project, "clone", "-q", str(project), str(place))
        _identity(place)
        _age(place, 3)
        return place

    @pytest.fixture
    def today(self, seams: CloneSeams) -> CloneSeams:
        return replace(seams, now_fn=time.time)

    def test_it_goes_once_quiet_and_held_elsewhere(
        self, project: Path, old: Path, today: CloneSeams
    ) -> None:
        verdict = remove_clone(old, main=project, seams=today)

        assert verdict.reasons == ()
        assert verdict.clone == old
        assert list(old.parent.iterdir()) == []

    def test_one_deeper_in_such_an_entry_goes_too(
        self, project: Path, old: Path, today: CloneSeams
    ) -> None:
        holder = old.parent / "holder"
        holder.mkdir()
        moved = old.rename(holder / "c")

        assert remove_clone(moved, main=project, seams=today).removable
        assert list(holder.iterdir()) == []

    def test_a_file_written_lately_keeps_it(
        self, project: Path, old: Path, today: CloneSeams
    ) -> None:
        (old / "deep").mkdir()
        (old / "deep" / "new.log").write_text("x", encoding="utf-8")

        with pytest.raises(NotAClonePathError, match="written to in the last"):
            remove_clone(old, main=project, seams=today)
        assert old.is_dir()

    def test_a_commit_that_is_only_there_keeps_it(
        self, project: Path, old: Path, today: CloneSeams
    ) -> None:
        commit_content(old, "work")
        _age(old, 3)

        assert not remove_clone(old, main=project, seams=today).removable
        assert old.is_dir()

    def test_the_old_directory_of_a_live_session_keeps_it(
        self, project: Path, old: Path, today: CloneSeams
    ) -> None:
        place = old.rename(old.parent / "s-20260101T000000Z-11111111")
        live = replace(today, live_sessions_fn=lambda: frozenset({_SESSION}))

        assert "session" in _reasons(place, project, live)

    def test_a_clone_there_that_borrows_objects_keeps_the_lender(
        self, project: Path, clone: Path, old: Path, seams: CloneSeams
    ) -> None:
        lent = old / ".git" / "objects" / "info" / "alternates"
        lent.write_text(f"{clone / '.git' / 'objects'}\n", encoding="utf-8")

        assert f"{old} borrows its objects" in _reasons(clone, project, seams)

    @pytest.mark.parametrize("name", ["", "ttl-24h"])
    def test_scratch_and_its_folders_are_no_entry(
        self, project: Path, old: Path, today: CloneSeams, name: str
    ) -> None:
        with pytest.raises(NotAClonePathError, match="not an entry of scratch"):
            judge_clone(old.parent / name, main=project, seams=today)


class TestWhatIsHeld:
    def test_a_clean_clone_is_removable_and_names_the_holder(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        verdict = judge_clone(clone, main=project, seams=seams)

        assert verdict.reasons == ()
        assert verdict.holders == (f"the main checkout {project}",)

    def test_the_entry_itself_can_be_the_clone(self, project: Path, seams: CloneSeams) -> None:
        entry = _entry(project, "whole")
        run_git(project, "clone", "-q", str(project), str(entry))

        assert _reasons(entry, project, seams) == ""

    @pytest.mark.parametrize("where", ["branch", "detached", "tag", "stash", "other ref"])
    def test_a_commit_that_is_only_there_refuses(
        self, project: Path, clone: Path, seams: CloneSeams, where: str
    ) -> None:
        if where == "stash":
            (clone / ".gitignore").write_text("changed\n", encoding="utf-8")
            run_git(clone, "stash", "-q")
            sha = _out(clone, "rev-parse", "refs/stash")
        else:
            run_git(clone, "checkout", "-q", "--detach")
            commit_content(clone, "work")
            sha = _out(clone, "rev-parse", "HEAD")
            back = {
                "branch": ("branch", "w"),
                "tag": ("tag", "w"),
                "other ref": ("update-ref", "refs/keep/w", "HEAD"),
            }.get(where)
            if back:
                run_git(clone, *back)
                run_git(clone, "checkout", "-q", "main")
                shutil.rmtree(clone / ".git" / "logs")

        assert sha[:12] in _reasons(clone, project, seams)

    def test_a_commit_only_a_reflog_knows_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        commit_content(clone, "work")
        sha = _out(clone, "rev-parse", "HEAD")
        run_git(clone, "reset", "-q", "--hard", "HEAD~1")

        assert sha[:12] in _reasons(clone, project, seams)

    def test_what_a_remote_once_held_does_not_count_against_it(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        """A tracking ref is the remote's work, fetched: nobody made it here."""
        run_git(project, "checkout", "-q", "-b", "gone")
        commit_content(project, "gone")
        run_git(clone, "fetch", "-q")
        run_git(project, "checkout", "-q", "main")
        run_git(project, "branch", "-q", "-D", "gone")

        assert _reasons(clone, project, seams) == ""

    def test_the_copy_of_a_remote_it_no_longer_has_counts(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        """Nothing can say any more that somebody else holds that work."""
        commit_content(clone, "work")
        sha = _out(clone, "rev-parse", "HEAD")
        run_git(clone, "update-ref", "refs/remotes/former/x", "HEAD")
        run_git(clone, "reset", "-q", "--hard", "HEAD~1")
        shutil.rmtree(clone / ".git" / "logs")

        assert sha[:12] in _reasons(clone, project, seams)

    def test_the_copy_of_a_remote_that_was_not_read_counts(
        self, project: Path, clone: Path, seams: CloneSeams, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        run_git(project, "clone", "-q", str(project), str(other))
        _identity(other)
        commit_content(other, "elsewhere")
        run_git(clone, "remote", "add", "other", str(other))
        run_git(clone, "fetch", "-q", "other")

        assert _out(other, "rev-parse", "HEAD")[:12] in _reasons(clone, project, seams)

    def test_work_pushed_to_the_main_checkout_is_held(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        run_git(clone, "checkout", "-q", "-b", "w")
        commit_content(clone, "work")
        run_git(clone, "push", "-q", "origin", "w")

        assert _reasons(clone, project, seams) == ""

    def test_an_annotated_tag_that_is_only_there_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        run_git(clone, "tag", "-a", "v1", "-m", "words only here")

        assert "tag v1" in _reasons(clone, project, seams)


class TestWhichRemoteCounts:
    def test_another_host_is_read_live(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        run_git(clone, "remote", "set-url", "origin", _URL)
        tip = _out(project, "rev-parse", "main")
        asked: list[tuple[Path, str]] = []

        def listing(repo: Path, url: str) -> RemoteRefs:
            asked.append((repo, url))
            return RemoteRefs(url, refs=(("refs/heads/main", tip),))

        verdict = judge_clone(clone, main=project, seams=replace(seams, listing_fn=listing))

        assert verdict.reasons == ()
        assert asked == [
            (project, _URL)
        ], "never from inside the clone, whose config is not trusted"

    def test_a_live_tip_the_clone_never_fetched_still_holds_its_work(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        run_git(clone, "remote", "set-url", "origin", _URL)
        commit_content(project, "later")
        tip = _out(project, "rev-parse", "main")
        listing = RemoteRefs(_URL, refs=(("refs/heads/main", tip),))

        assert _reasons(clone, project, replace(seams, listing_fn=lambda _r, _u: listing)) == ""

    def test_an_unread_remote_refuses(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        run_git(clone, "remote", "set-url", "origin", _URL)

        assert "no network in tests" in _reasons(clone, project, seams)

    @pytest.mark.parametrize("form", ["{}", "file://{}"])
    def test_another_folder_does_not_count(
        self, project: Path, clone: Path, seams: CloneSeams, tmp_path: Path, form: str
    ) -> None:
        other = tmp_path / "other"
        run_git(project, "clone", "-q", str(project), str(other))
        run_git(clone, "remote", "set-url", "origin", form.format(other))

        assert "nothing can be proven" in _reasons(clone, project, seams)

    def test_the_main_checkout_counts_as_a_file_address(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        run_git(clone, "remote", "set-url", "origin", f"file://{project}/.git")

        assert _reasons(clone, project, seams) == ""

    def test_no_remote_says_that_nothing_can_be_proven(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        run_git(clone, "remote", "remove", "origin")

        assert "nothing can be proven" in _reasons(clone, project, seams)


def _write(relative: str) -> Callable[[Path], None]:
    def write(clone: Path) -> None:
        path = clone / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")

    return write


def _git(*args: str) -> Callable[[Path], None]:
    return lambda clone: run_git(clone, *args)


class TestWhatElseRefuses:
    @pytest.mark.parametrize(
        ("change", "said"),
        [
            (_write("new.txt"), "new.txt"),
            (_write("a.log"), "a.log"),
            (_write(".gitignore"), ".gitignore"),
            (_write(".git/MERGE_HEAD"), "in progress"),
            (_write(".git/rebase-merge/done"), "in progress"),
            (_write(".git/worktrees/w/HEAD"), "linked worktree"),
            (_write(".git/modules/m/HEAD"), "submodule"),
            (_write(".git/lfs/objects/aa/bb"), "large file"),
            (_write(".git/hooks/pre-commit"), "pre-commit"),
            (_git("update-index", "--assume-unchanged", ".gitignore"), "hidden"),
            (_git("update-index", "--skip-worktree", ".gitignore"), "hidden"),
            (_git("config", "core.fsmonitor", "./run"), "core.fsmonitor"),
            (_git("config", "filter.x.clean", "./run"), "filter.x.clean"),
            (_git("config", "include.path", "more"), "include.path"),
            (_git("config", "core.ignoreStat", "true"), "core.ignorestat"),
        ],
    )
    def test_each_with_its_name(
        self,
        project: Path,
        clone: Path,
        seams: CloneSeams,
        change: Callable[[Path], None],
        said: str,
    ) -> None:
        change(clone)

        assert said in _reasons(clone, project, seams)

    def test_the_hook_the_daemon_writes_itself_is_no_reason(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        assert install_pre_push_hook(clone) == "installed"

        assert _reasons(clone, project, seams) == ""

    def test_a_hook_folder_named_inside_the_git_folder_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        _write(".git/husky/pre-commit")(clone)
        run_git(clone, "config", "core.hooksPath", ".git/husky")

        assert "core.hooksPath" in _reasons(clone, project, seams)

    @pytest.mark.parametrize("folder", [".git/hooks", "tracked-hooks"])
    def test_another_hook_folder_is_judged_by_what_it_holds(
        self, project: Path, clone: Path, seams: CloneSeams, folder: str
    ) -> None:
        run_git(clone, "config", "core.hooksPath", folder)

        assert _reasons(clone, project, seams) == ""

    def test_a_sample_hook_is_no_reason(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        _write(".git/hooks/pre-push.sample")(clone)

        assert _reasons(clone, project, seams) == ""

    def test_a_repository_recorded_inside_it_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        """Its outer commit is pushed and git's status is clean; its own commits are only there."""
        inner = clone / "inner"
        run_git(clone, "init", "-q", str(inner))
        _identity(inner)
        commit_content(inner, "only here")
        run_git(clone, "add", "inner")
        run_git(clone, "commit", "-qm", "record it")
        run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")
        assert _out(clone, "status", "--porcelain") == ""

        assert "inner" in _reasons(clone, project, seams)

    def test_a_submodule_that_was_never_filled_is_no_reason(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        link = f"160000,{_out(clone, 'rev-parse', 'HEAD')},inner"
        run_git(clone, "update-index", "--add", "--cacheinfo", link)
        run_git(clone, "commit", "-qm", "record it")
        run_git(clone, "push", "-q", "origin", "HEAD:refs/heads/w")
        (clone / "inner").mkdir()

        assert _reasons(clone, project, seams) == ""

    def test_a_bare_repository_is_said_to_be_not_judged(
        self, project: Path, seams: CloneSeams
    ) -> None:
        place = _entry(project, "bare") / "r.git"
        run_git(project, "clone", "-q", "--bare", str(project), str(place))

        with pytest.raises(NotAClonePathError, match="bare repository, which is not judged"):
            judge_clone(place, main=project, seams=seams)

    def test_no_program_the_clone_names_is_run(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        mark = clone.parent / "ran"
        script = clone.parent / "run.sh"
        script.write_text(f"#!/bin/sh\ntouch '{mark}'\ncat\n", encoding="utf-8")
        script.chmod(0o755)
        run_git(clone, "config", "core.fsmonitor", str(script))
        run_git(clone, "config", "filter.x.clean", str(script))
        _write(".git/info/attributes")(clone)
        (clone / ".git/info/attributes").write_text("* filter=x\n", encoding="utf-8")
        os.utime(clone / ".gitignore", (1, 1))

        assert not judge_clone(clone, main=project, seams=seams).removable
        assert not mark.exists()

    def test_a_linked_worktree_goes_by_its_own_command(
        self, project: Path, seams: CloneSeams
    ) -> None:
        place = _entry(project, "wt") / "w"
        run_git(project, "worktree", "add", "-q", "--detach", str(place))

        with pytest.raises(NotAClonePathError, match="worktree"):
            judge_clone(place, main=project, seams=seams)

    def test_a_process_in_it_refuses(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        for reading in (
            ProcessCwdReading({7: clone / ".git"}, ()),
            ProcessCwdReading({7: Path("/")}, (), open_paths={7: (clone / ".gitignore",)}),
        ):
            busy = replace(seams, processes_fn=lambda reading=reading: reading)
            assert "process 7" in _reasons(clone, project, busy)

    def test_an_unreadable_process_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        hidden = replace(seams, processes_fn=lambda: ProcessCwdReading({}, (9,)))

        assert "process 9" in _reasons(clone, project, hidden)

    def test_a_clone_touched_in_the_last_hours_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        assert "hours" in _reasons(clone, project, replace(seams, now_fn=time.time))

    def test_a_live_sessions_own_entry_refuses(self, project: Path, seams: CloneSeams) -> None:
        place = _entry(project, f"s-20260101-{_SESSION}") / "c"
        run_git(project, "clone", "-q", str(project), str(place))
        live = replace(seams, live_sessions_fn=lambda: frozenset({_SESSION}))

        assert "session" in _reasons(place, project, live)

    def test_a_repository_that_borrows_its_objects_refuses(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        borrower = _entry(project, "borrower") / "b"
        run_git(project, "clone", "-q", "--shared", str(clone), str(borrower))

        assert str(borrower) in _reasons(clone, project, seams)

    def test_a_mount_in_it_refuses(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        mounted = replace(seams, mounts_fn=lambda: (clone / "m",))

        assert "mount" in _reasons(clone, project, mounted)


class TestTheCommand:
    @pytest.fixture
    def run(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
        """``scratch remove-clone`` with the clock a day on and no process seen."""
        (project / ".claude" / "hooks-daemon").mkdir(parents=True)
        real = CloneSeams
        monkeypatch.setattr(
            scratch_clone_removal,
            "CloneSeams",
            lambda **given: real(
                **{
                    **given,
                    "now_fn": lambda: time.time() + _DAY,
                    "processes_fn": lambda: ProcessCwdReading({}, ()),
                }
            ),
        )

        def run(*argv: str) -> int:
            args = build_parser().parse_args(["scratch", "remove-clone", *argv])
            args.project_root = project
            code: int = args.func(args)
            return code

        return run

    def test_a_dry_run_then_the_delete(
        self, clone: Path, run: Callable[..., int], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert run("--dry-run", str(clone)) == 0
        assert "Would delete" in capsys.readouterr().out
        assert clone.exists()

        assert run(str(clone)) == 0
        assert "held by the main checkout" in capsys.readouterr().out
        assert not clone.exists()

    def test_a_refusal_lists_every_reason(
        self, clone: Path, run: Callable[..., int], capsys: pytest.CaptureFixture[str]
    ) -> None:
        _write("new.txt")(clone)
        commit_content(clone, "work")

        assert run(str(clone)) == 1
        said = capsys.readouterr().err
        assert "new.txt" in said
        assert "no live branch or tag holds 1 commit" in said

    def test_a_path_that_is_no_clone_is_a_usage_error(
        self, project: Path, run: Callable[..., int], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert run(str(project)) == 2
        assert "is not in" in capsys.readouterr().err


class TestRemoval:
    def test_only_the_clone_goes(self, project: Path, clone: Path, seams: CloneSeams) -> None:
        note = clone.parent / "note.txt"
        note.write_text("mine\n", encoding="utf-8")

        verdict = remove_clone(clone, main=project, seams=seams)

        assert verdict.removable
        assert [p.name for p in clone.parent.iterdir()] == ["note.txt"]
        assert _out(project, "status", "--porcelain") == ""

    def test_a_refused_clone_is_untouched(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        _write("new.txt")(clone)

        assert not remove_clone(clone, main=project, seams=seams).removable
        assert (clone / "new.txt").exists()

    def test_a_change_between_proof_and_delete_puts_it_back(
        self, project: Path, clone: Path, seams: CloneSeams
    ) -> None:
        late = replace(seams, before_recheck_fn=_write("late.txt"))

        verdict = remove_clone(clone, main=project, seams=late)

        assert "late.txt" in "; ".join(verdict.reasons)
        assert (clone / "late.txt").exists()
        assert [p.name for p in clone.parent.iterdir()] == ["c"]
