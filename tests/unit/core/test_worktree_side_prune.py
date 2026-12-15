"""A prune that spares worktree records live on the other side (Plan 00646, Task 1.2).

``git worktree prune`` has no per-path form, so a record that may be live on
the other side of a shared checkout is locked for the length of the prune (git
skips locked records) and unlocked straight after.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.worktree_side import (
    SPARE_LOCK_STALE_SECONDS,
    mark_origin,
    prune_sparing_other_side,
    release_spare_lock,
    spare_lock_reason,
)
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord, parse_worktree_porcelain

FOREIGN_ROOT = "/nonexistent-root"
TIMEOUT = 30.0


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _add(repo: Path, name: str) -> Path:
    path = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "-b", name, str(path))
    return path


def _foreign(repo: Path, name: str) -> Path:
    """A worktree recorded in the other side's form: missing here, live there."""
    wt = _add(repo, name)
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = Path(f"{FOREIGN_ROOT}/wts/{name}")
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return recorded


def _records(repo: Path) -> dict[Path, tuple[bool, str | None]]:
    listing = parse_worktree_porcelain(_git(repo, "worktree", "list", "--porcelain"))
    return {r.path: (r.locked, r.lock_reason) for r in listing}


def _gone_marked(repo: Path, name: str) -> Path:
    wt = _add(repo, name)
    mark_origin(wt, repo)
    shutil.rmtree(wt)
    return wt


class TestPruneSparingOtherSide:
    def test_foreign_side_record_survives_and_is_left_unlocked(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert recorded in outcome.spared
        assert _records(main_repo)[recorded] == (False, None)

    def test_unverifiable_record_survives(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-unmarked")
        shutil.rmtree(wt)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt in _records(main_repo)
        assert wt in outcome.spared

    def test_truly_gone_record_is_pruned(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-gone")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt not in _records(main_repo)
        assert outcome.spared == ()

    def test_live_worktree_untouched(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-live")
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert _records(main_repo)[wt] == (False, None)

    def test_someone_elses_lock_is_kept(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-held")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(recorded))
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert _records(main_repo)[recorded] == (True, "owner hold")

    def test_stale_spare_lock_on_a_truly_gone_record_is_lifted_and_pruned(
        self, main_repo: Path
    ) -> None:
        wt = _gone_marked(main_repo, "wt-stale")
        _git(main_repo, "worktree", "lock", "--reason", spare_lock_reason(main_repo), str(wt))
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)

    def test_from_a_linked_worktree(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-far")
        here = _add(main_repo, "wt-here")
        prune_sparing_other_side(here, timeout=TIMEOUT)
        assert _records(main_repo)[recorded] == (False, None)

    def test_unclassifiable_repository_is_not_pruned(self, tmp_path: Path) -> None:
        outcome = prune_sparing_other_side(tmp_path / "not-a-repo", timeout=TIMEOUT)
        assert outcome.pruned is False
        assert outcome.problems

    def test_a_failed_lock_cancels_the_prune_and_undoes_earlier_locks(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _foreign(main_repo, "wt-a")
        second = _foreign(main_repo, "wt-b")
        real_place = worktree_side._place_lock
        real_git = worktree_side.run_git

        def failing_place(admin_dir: Path, reason: str) -> None:
            if admin_dir.name == "wt-b":
                raise PermissionError(13, "injected", str(admin_dir))
            real_place(admin_dir, reason)

        def no_prune(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args == ("worktree", "prune"):
                raise AssertionError("prune must not run after a failed lock")
            return real_git(cwd, *args, timeout=timeout)

        monkeypatch.setattr(worktree_side, "_place_lock", failing_place)
        monkeypatch.setattr(worktree_side, "run_git", no_prune)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("injected" in p for p in outcome.problems)
        records = _records(main_repo)
        assert records[first] == (False, None)
        assert records[second] == (False, None)

    def test_a_passed_deadline_prunes_nothing(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-late")
        outcome = prune_sparing_other_side(
            main_repo, timeout=TIMEOUT, deadline=time.monotonic() - 1
        )
        assert outcome.pruned is False
        assert outcome.problems
        assert wt in _records(main_repo)

    def test_five_git_calls_whatever_the_record_count_all_inside_the_deadline(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Re-review finding A: locks are files, so the record count costs no
        # git call, and a checkout with many spared records still prunes.
        foreign = [_foreign(main_repo, f"wt-b{n}") for n in range(6)]
        gone = _gone_marked(main_repo, "wt-bgone")
        real = worktree_side.run_git
        latest_ends: list[float] = []

        def recording(
            cwd: Path, *args: str, timeout: float, **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            # The latest this call could end: when it starts plus its timeout.
            latest_ends.append(time.monotonic() + timeout)
            return real(cwd, *args, timeout=TIMEOUT, **kwargs)

        monkeypatch.setattr(worktree_side, "run_git", recording)
        window = 8.0
        deadline = time.monotonic() + window
        outcome = prune_sparing_other_side(main_repo, timeout=window, deadline=deadline)
        assert outcome.pruned is True
        assert len(outcome.spared) == 6
        # listing (2) + the prune dry-run + the gone record's symbolic-ref, HEAD,
        # per-worktree refs, git version and reflog list (5) + HEAD's reflog entries and
        # the id its oldest entry moved from (2) + the remote-tracking ref listing for
        # the live holder read + one reachability check + re-listing (2) + the prune
        # dry-run again + prune; the spared records add none.
        assert len(latest_ends) == 16
        assert max(latest_ends) <= deadline
        assert all(_records(main_repo)[path] == (False, None) for path in foreign)
        assert gone not in _records(main_repo)

    def test_too_short_a_window_prunes_nothing(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _gone_marked(main_repo, "wt-sgone")
        clock = [0.0]
        monkeypatch.setattr(
            worktree_side, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time)
        )
        # 2 s over five calls is 0.4 s each, under the 0.5 s floor.
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT, deadline=2.0)
        assert outcome.pruned is False
        assert any("too little time" in p for p in outcome.problems)
        assert wt in _records(main_repo)

    def test_an_unreadable_admin_entry_cancels_instead_of_raising(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Re-review nit D: a read error is a cancelled prune, never an escape.
        recorded = _foreign(main_repo, "wt-unread")
        theirs = spare_lock_reason(Path(FOREIGN_ROOT))
        _git(main_repo, "worktree", "lock", "--reason", theirs, str(recorded))

        def unreadable(common: Path, record: WorktreeRecord) -> float | None:
            raise PermissionError(13, "injected", str(record.path))

        monkeypatch.setattr(worktree_side, "_lock_age", unreadable)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("injected" in p for p in outcome.problems)

    def test_a_non_ascii_main_checkout_still_recognises_its_own_leftover_lock(
        self, tmp_path: Path
    ) -> None:
        # Third review finding E: porcelain C-quotes a non-ASCII reason.
        repo = tmp_path / "josé" / "main"
        repo.mkdir(parents=True)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.email", "t@example.com")
        _git(repo, "config", "user.name", "t")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
        recorded = _foreign(repo, "wt-utf8")
        _git(repo, "worktree", "lock", "--reason", spare_lock_reason(repo), str(recorded))
        gone = _gone_marked(repo, "wt-utf8-gone")
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert _records(repo)[recorded] == (False, None)
        assert gone not in _records(repo)

    def test_a_failed_lock_write_leaves_no_empty_lock(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Third review nit F: an empty `locked` file reads as a deliberate hold.
        recorded = _foreign(main_repo, "wt-full")
        real_open = Path.open

        def full_disk(self: Path, *args: Any, **kwargs: Any) -> Any:
            handle = real_open(self, *args, **kwargs)
            if self.name == "locked":
                handle.close()
                raise OSError(28, "No space left on device", str(self))
            return handle

        monkeypatch.setattr(Path, "open", full_disk)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert not (main_repo / ".git" / "worktrees" / "wt-full" / "locked").exists()
        assert _records(main_repo)[recorded] == (False, None)

    def test_a_spared_record_with_no_admin_entry_cancels_with_a_reason(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Third review nit G: a record no admin `gitdir` names exactly (git
        # 2.48+ relative links list absolute paths) cannot be locked, so a
        # prune cannot spare it and is cancelled.
        recorded = _foreign(main_repo, "wt-orphan")
        gone = _gone_marked(main_repo, "wt-orphan-gone")
        real = worktree_side._admin_names_for

        def unmatched(path: Path, common: Path) -> tuple[str, ...]:
            return () if path == recorded else real(path, common)

        monkeypatch.setattr(worktree_side, "_admin_names_for", unmatched)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        listed = _records(main_repo)
        assert outcome.pruned is False
        assert any("admin entry" in p for p in outcome.problems)
        assert gone in listed
        assert listed[recorded] == (False, None)

    def test_a_lock_placed_by_git_after_the_listing_is_never_overwritten(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded = _foreign(main_repo, "wt-raced")
        real = worktree_side._place_lock

        def raced(admin_dir: Path, reason: str) -> None:
            _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(recorded))
            real(admin_dir, reason)

        monkeypatch.setattr(worktree_side, "_place_lock", raced)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert _records(main_repo)[recorded] == (True, "owner hold")

    def test_another_sides_fresh_spare_lock_cancels_the_prune(self, main_repo: Path) -> None:
        # Review finding: that lock goes when the other prune ends, maybe mid-way.
        recorded = _foreign(main_repo, "wt-theirs")
        theirs = spare_lock_reason(Path(FOREIGN_ROOT))
        _git(main_repo, "worktree", "lock", "--reason", theirs, str(recorded))
        wt = _gone_marked(main_repo, "wt-waits")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("another side's prune" in p for p in outcome.problems)
        assert wt in _records(main_repo)
        assert _records(main_repo)[recorded] == (True, theirs)

    def test_another_sides_stale_spare_lock_holds_and_is_left(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-old")
        theirs = spare_lock_reason(Path(FOREIGN_ROOT))
        _git(main_repo, "worktree", "lock", "--reason", theirs, str(recorded))
        old = time.time() - SPARE_LOCK_STALE_SECONDS - 60
        os.utime(main_repo / ".git" / "worktrees" / "wt-old" / "locked", (old, old))
        wt = _gone_marked(main_repo, "wt-goes")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt not in _records(main_repo)
        assert _records(main_repo)[recorded] == (True, theirs)

    def test_this_sides_leftover_spare_lock_is_released_after(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-mine")
        _git(main_repo, "worktree", "lock", "--reason", spare_lock_reason(main_repo), str(recorded))
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert _records(main_repo)[recorded] == (False, None)

    def test_a_record_added_before_the_prune_cancels_it(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Review nit: the records are listed again just before the prune.
        real = worktree_side.run_git
        listings = [0]
        late: list[Path] = []

        def racing(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "list"):
                listings[0] += 1
                if listings[0] == 2:
                    late.append(_foreign(main_repo, "wt-late-arrival"))
            if args == ("worktree", "prune"):
                raise AssertionError("the prune must be cancelled")
            return real(cwd, *args, timeout=timeout)

        _foreign(main_repo, "wt-early")
        monkeypatch.setattr(worktree_side, "run_git", racing)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("is not locked" in p for p in outcome.problems)
        assert late[0] in _records(main_repo)
        assert all(not locked for locked, _ in _records(main_repo).values())

    def test_a_failed_prune_still_unlocks(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded = _foreign(main_repo, "wt-c")
        real = worktree_side.run_git

        def failing(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "prune"):
                return subprocess.CompletedProcess(list(args), 128, "", "fatal: prune broke")
            return real(cwd, *args, timeout=timeout)

        monkeypatch.setattr(worktree_side, "run_git", failing)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("prune broke" in p for p in outcome.problems)
        assert _records(main_repo)[recorded] == (False, None)


def _gone_detached(repo: Path, name: str, *, commit: bool) -> tuple[Path, str]:
    """A marked detached worktree, optionally with a commit of its own, then removed."""
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(wt))
    mark_origin(wt, repo)
    if commit:
        (wt / "work.txt").write_text(name)
        _git(wt, "add", "work.txt")
        _git(wt, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", name)
    sha = _git(wt, "rev-parse", "HEAD").strip()
    shutil.rmtree(wt)
    return wt, sha


class TestPruneSparesUnheldDetachedHeads:
    def test_unreferenced_detached_head_is_spared_and_named(self, main_repo: Path) -> None:
        wt, sha = _gone_detached(main_repo, "det-lost", commit=True)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt in _records(main_repo)
        assert wt in outcome.unheld
        assert any(sha in p and str(wt) in p for p in outcome.problems)
        assert _records(main_repo)[wt] == (False, None)

    def test_detached_head_held_by_a_branch_is_pruned(self, main_repo: Path) -> None:
        wt, _ = _gone_detached(main_repo, "det-held", commit=False)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)
        assert outcome.unheld == ()

    def test_detached_head_held_by_a_later_branch_is_pruned(self, main_repo: Path) -> None:
        wt, sha = _gone_detached(main_repo, "det-saved", commit=True)
        _git(main_repo, "branch", "saved", sha)
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)

    @staticmethod
    def _with_origin(repo: Path) -> Path:
        origin = repo.parent / "origin.git"
        _git(repo.parent, "init", "-q", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "origin", "main")
        return origin

    def test_a_commit_only_a_stale_tracking_ref_holds_is_spared(self, main_repo: Path) -> None:
        """The remote no longer has the branch; a later pruning fetch would drop the ref."""
        self._with_origin(main_repo)
        wt, sha = _gone_detached(main_repo, "det-stale", commit=True)
        _git(main_repo, "update-ref", "refs/remotes/origin/x", sha)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld

    def test_a_commit_held_only_through_an_unreadable_remote_is_spared(
        self, main_repo: Path
    ) -> None:
        self._with_origin(main_repo)
        wt, sha = _gone_detached(main_repo, "det-unread", commit=True)
        _git(main_repo, "push", "-q", "origin", f"{sha}:refs/heads/x")
        _git(main_repo, "fetch", "-q", "origin")
        _git(main_repo, "remote", "set-url", "origin", str(main_repo.parent / "gone.git"))
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld

    def test_tracking_refs_that_cannot_be_listed_spare_every_record_with_commits(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt, _ = _gone_detached(main_repo, "det-unlisted", commit=False)
        monkeypatch.setattr(
            worktree_side, "stale_tracking_refs", lambda *_a, **_k: "could not be listed"
        )
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert any("could not be listed" in p and str(wt) in p for p in outcome.problems)

    def test_a_commit_the_live_remote_holds_is_pruned(self, main_repo: Path) -> None:
        self._with_origin(main_repo)
        wt, sha = _gone_detached(main_repo, "det-live", commit=True)
        _git(main_repo, "push", "-q", "origin", f"{sha}:refs/heads/x")
        _git(main_repo, "fetch", "-q", "origin")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)
        assert outcome.unheld == ()

    def test_unreadable_head_is_spared(self, main_repo: Path) -> None:
        wt, _ = _gone_detached(main_repo, "det-bad", commit=False)
        (main_repo / ".git" / "worktrees" / "det-bad" / "HEAD").write_text("garbage\n")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld

    def test_missing_head_file_is_spared(self, main_repo: Path) -> None:
        wt, _ = _gone_detached(main_repo, "det-nohead", commit=False)
        (main_repo / ".git" / "worktrees" / "det-nohead" / "HEAD").unlink()
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in outcome.unheld

    def test_branch_registration_is_pruned_as_before(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "on-branch")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)
        assert outcome.unheld == ()

    def test_a_commit_only_the_registration_reflog_holds_is_spared(self, main_repo: Path) -> None:
        # HEAD moved back onto main, so HEAD is held; the commit made before is
        # only in the registration's logs/HEAD, which the prune deletes.
        wt, lost = _gone_detached(main_repo, "det-moved", commit=True)
        admin = main_repo / ".git" / "worktrees" / "det-moved"
        (admin / "HEAD").write_text(_git(main_repo, "rev-parse", "main").strip() + "\n")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld
        assert any(lost in p for p in outcome.problems)

    def test_a_symbolic_head_naming_a_deleted_branch_is_spared(self, main_repo: Path) -> None:
        # Git cannot read a reflog through a HEAD that names no commit, so the
        # record is spared rather than pruned unchecked.
        wt, _ = _gone_detached(main_repo, "det-sym", commit=True)
        admin = main_repo / ".git" / "worktrees" / "det-sym"
        (admin / "HEAD").write_text("ref: refs/heads/deleted-branch\n")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld
        assert any(
            "git branch deleted-branch <sha>" in p and "git worktree prune" in p
            for p in outcome.problems
        )

    def test_the_warning_names_the_recovery_and_it_works(self, main_repo: Path) -> None:
        wt, lost = _gone_detached(main_repo, "det-recover", commit=True)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert any(f"git branch <name> {lost}" in p for p in outcome.problems)
        _git(main_repo, "branch", "rescued", lost)
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)

    def test_every_registration_is_judged_by_one_rev_list(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for n in range(3):
            _gone_detached(main_repo, f"det-many{n}", commit=True)
        real = worktree_side.run_git
        rev_lists: list[tuple[str, ...]] = []

        def recording(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "rev-list" in args:
                rev_lists.append(args)
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(worktree_side, "run_git", recording)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert len(outcome.unheld) == 3
        assert len(rev_lists) == 1

    def test_a_failed_reachability_check_spares(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt, _ = _gone_detached(main_repo, "det-slow", commit=False)
        real = worktree_side.run_git

        def failing(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "rev-list" in args:
                return subprocess.CompletedProcess(args, 124, "", "timed out")
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(worktree_side, "run_git", failing)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt in _records(main_repo)
        assert wt in outcome.unheld


def _record_of(repo: Path, path: Path) -> WorktreeRecord:
    listing = parse_worktree_porcelain(_git(repo, "worktree", "list", "--porcelain"))
    return next(r for r in listing if r.path == path)


class TestReleaseSpareLock:
    @pytest.mark.parametrize("root", ["this", "other"])
    def test_releases_either_sides_spare_lock(self, main_repo: Path, root: str) -> None:
        wt = _add(main_repo, f"wt-r1-{root}")
        side = main_repo if root == "this" else Path(FOREIGN_ROOT)
        _git(main_repo, "worktree", "lock", "--reason", spare_lock_reason(side), str(wt))
        assert release_spare_lock(main_repo, _record_of(main_repo, wt), timeout=TIMEOUT) is True
        assert _records(main_repo)[wt] == (False, None)

    def test_keeps_any_other_lock(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-r2")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(wt))
        assert release_spare_lock(main_repo, _record_of(main_repo, wt), timeout=TIMEOUT) is False
        assert _records(main_repo)[wt] == (True, "owner hold")

    def test_unlocked_worktree_is_a_no_op(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-r3")
        assert release_spare_lock(main_repo, _record_of(main_repo, wt), timeout=TIMEOUT) is False


class TestMarkOrigin:
    def test_marked_then_deleted_worktree_is_truly_gone(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-m")
        sides = {c.record.path: c.side for c in worktree_side.classify_worktrees(main_repo)}
        assert sides[wt] is worktree_side.WorktreeSide.TRULY_GONE

    def test_missing_git_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            mark_origin(tmp_path / "nowhere", tmp_path)
