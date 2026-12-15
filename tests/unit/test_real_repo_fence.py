"""The session fence that stops a test from letting the daemon act on a real repository.

A background hygiene run once removed a real remote branch because a test left the
project root pointing at the checkout pytest ran in. The fence refuses (and records) any
acting git command and any hygiene kick aimed at a git repository outside the tmp area;
``tests/conftest.py`` fails the test at teardown, whichever thread the action came from.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.real_repo_fence import (
    HYGIENE_THREAD_NAME,
    RealRepoFence,
    acting_git,
    installed_fence,
    join_hygiene_threads,
)

_REAL_CHECKOUT = Path(__file__).resolve().parents[2]

#: A wait for a thread that has been told to finish: generous, it is only a hang guard.
_FINISHING_THREAD_SECONDS = 30.0
#: A join when no hygiene thread exists, so it returns at once whatever the bound.
_NOTHING_TO_JOIN_SECONDS = 1.0
#: A deliberately short join of a thread that will NOT finish, to see it reported stuck.
_STUCK_THREAD_PROBE_SECONDS = 0.05


def _hold(release: threading.Event) -> HandoverRemoval:
    """A hygiene step that blocks until ``release`` is set."""
    release.wait(timeout=_FINISHING_THREAD_SECONDS)
    return HandoverRemoval()


class TestJoinHygieneThreads:
    """A hygiene thread must not outlive the test that started it."""

    def test_no_thread_means_nothing_stuck(self) -> None:
        assert join_hygiene_threads(timeout=_NOTHING_TO_JOIN_SECONDS) == []

    def test_a_thread_that_finishes_is_joined(self) -> None:
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name=HYGIENE_THREAD_NAME, daemon=True)
        thread.start()
        release.set()
        assert join_hygiene_threads(timeout=_FINISHING_THREAD_SECONDS) == []
        assert not thread.is_alive()

    def test_a_thread_that_will_not_finish_is_reported(self) -> None:
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name=HYGIENE_THREAD_NAME, daemon=True)
        thread.start()
        try:
            assert join_hygiene_threads(timeout=_STUCK_THREAD_PROBE_SECONDS) == [
                HYGIENE_THREAD_NAME
            ]
        finally:
            release.set()
            thread.join(timeout=_FINISHING_THREAD_SECONDS)

    def test_a_test_that_patches_the_clock_is_not_failed_at_teardown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The join runs at teardown, while a test's own clock patch may still be live."""

        def _no_clock(*_a: object, **_kw: object) -> float:
            raise AssertionError("the clock was consulted")

        monkeypatch.setattr("time.monotonic", _no_clock)
        monkeypatch.setattr("time.time", _no_clock)
        assert join_hygiene_threads(timeout=_NOTHING_TO_JOIN_SECONDS) == []
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name=HYGIENE_THREAD_NAME, daemon=True)
        thread.start()
        release.set()
        assert join_hygiene_threads(timeout=_FINISHING_THREAD_SECONDS) == []

    def test_other_threads_are_left_alone(self) -> None:
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name="something-else", daemon=True)
        thread.start()
        try:
            assert join_hygiene_threads(timeout=_STUCK_THREAD_PROBE_SECONDS) == []
        finally:
            release.set()
            thread.join(timeout=_FINISHING_THREAD_SECONDS)


class TestActingGit:
    """Only commands that remove or publish are fenced; reads never are."""

    @pytest.mark.parametrize(
        "args",
        [
            ("push", "origin", "--delete", "x"),
            ("push", "--force-with-lease", "origin", ":x"),
            ("branch", "-D", "x"),
            ("branch", "-d", "x"),
            ("branch", "--delete", "x"),
            ("branch", "-df", "x"),
            ("worktree", "remove", "--force", "w"),
            ("worktree", "prune"),
            ("update-ref", "-d", "refs/heads/x"),
        ],
    )
    def test_acting(self, args: tuple[str, ...]) -> None:
        """Deleting, pushing and removing are acting."""
        assert acting_git(args) is True

    @pytest.mark.parametrize(
        "args",
        [
            ("branch", "--list"),
            ("branch", "newname"),
            ("rev-parse", "HEAD"),
            ("log", "-1"),
            ("worktree", "list", "--porcelain"),
            ("update-ref", "refs/heads/x", "HEAD"),
            ("fetch", "origin"),
        ],
    )
    def test_reading(self, args: tuple[str, ...]) -> None:
        """Reads and plain creation are not fenced."""
        assert acting_git(args) is False


class TestFence:
    """The location rule: a git repository outside the tmp area is never acted on."""

    def test_tmp_repo_is_allowed(self, tmp_git_repo: Path, tmp_path: Path) -> None:
        """A repository under a tmp root passes and records nothing."""
        fence = RealRepoFence([tmp_path])
        assert fence.permits(tmp_git_repo, "branch -D x") is True
        assert fence.drain() == []

    def test_repo_outside_tmp_is_refused_and_recorded(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        """A repository outside every tmp root is refused, naming the action and the path."""
        elsewhere = tmp_path / "somewhere-else"
        elsewhere.mkdir()
        fence = RealRepoFence([elsewhere])
        assert fence.permits(tmp_git_repo, "branch -D x") is False
        (message,) = fence.drain()
        assert "branch -D x" in message
        assert str(tmp_git_repo) in message

    def test_drain_empties_the_record(self, tmp_git_repo: Path, tmp_path: Path) -> None:
        """A drained violation is not reported twice."""
        fence = RealRepoFence([tmp_path / "nowhere"])
        fence.permits(tmp_git_repo, "push")
        assert len(fence.drain()) == 1
        assert fence.drain() == []

    def test_a_path_that_is_no_repository_is_allowed(self, tmp_path: Path) -> None:
        """Nothing can be acted on where there is no repository."""
        fence = RealRepoFence([tmp_path / "nowhere"])
        assert fence.permits(tmp_path, "push") is True
        assert fence.permits(Path("/no/such/place"), "push") is True
        assert fence.drain() == []

    def test_raise_if_violated_names_every_violation(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        """The teardown check fails with all of them, then the record is clear."""
        fence = RealRepoFence([tmp_path / "nowhere"])
        fence.permits(tmp_git_repo, "push")
        fence.permits(tmp_git_repo, "branch -D y")
        with pytest.raises(AssertionError, match="outside the tmp area") as caught:
            fence.raise_if_violated()
        assert "push" in str(caught.value)
        assert "branch -D y" in str(caught.value)
        fence.raise_if_violated()


class TestInstalledFence:
    """The session wiring, against this checkout (read, never acted on)."""

    def test_hygiene_kick_on_the_real_checkout_is_refused(self) -> None:
        """A kick aimed at this checkout starts nothing and is recorded."""
        started: list[object] = []
        runner = HygieneRunner(start=started.append)
        runner.kick(_REAL_CHECKOUT, BranchesConfig())
        violations = installed_fence().drain()
        assert started == []
        assert len(violations) == 1
        assert "hygiene" in violations[0]

    def test_hygiene_kick_on_a_tmp_repo_starts(self, tmp_git_repo: Path) -> None:
        """The same kick on a tmp repository runs as before."""
        started: list[object] = []
        runner = HygieneRunner(start=started.append)
        runner.kick(tmp_git_repo, BranchesConfig())
        assert len(started) == 1

    def test_a_background_thread_kick_is_recorded(self) -> None:
        """The record is shared, so an action off the test thread still fails the test."""
        runner = HygieneRunner(start=lambda job: None)
        thread = threading.Thread(
            target=runner.kick, args=(_REAL_CHECKOUT, BranchesConfig()), daemon=True
        )
        thread.start()
        thread.join(timeout=_FINISHING_THREAD_SECONDS)
        assert len(installed_fence().drain()) == 1

    def test_a_background_hygiene_run_is_started_on_a_named_thread(
        self, tmp_git_repo: Path
    ) -> None:
        """The default starter names its thread, which is what the teardown join looks for."""
        release = threading.Event()
        runner = HygieneRunner(owner=lambda *_a: _hold(release), sweep=lambda *_a: _hold(release))
        try:
            runner.kick(tmp_git_repo, BranchesConfig())
            assert [t.name for t in threading.enumerate()].count(HYGIENE_THREAD_NAME) >= 1
        finally:
            release.set()
            assert join_hygiene_threads(timeout=_FINISHING_THREAD_SECONDS) == []

    def test_an_acting_git_command_on_the_real_checkout_is_refused(self) -> None:
        """A branch delete through the daemon's git runner never runs here."""
        result = run_git(_REAL_CHECKOUT, "branch", "-D", "no-such-branch-for-the-fence-test")
        assert result.returncode != 0
        assert "fence" in result.stderr
        assert len(installed_fence().drain()) == 1

    def test_reading_the_real_checkout_still_works(self) -> None:
        """Read-only use of this checkout is not fenced."""
        result = run_git(_REAL_CHECKOUT, "rev-parse", "--git-dir")
        assert result.returncode == 0
        assert installed_fence().drain() == []

    def test_an_acting_git_command_on_a_tmp_repo_runs(self, tmp_git_repo: Path) -> None:
        """Acting inside the tmp area is untouched."""
        run_git(tmp_git_repo, "branch", "scratch-one")
        result = run_git(tmp_git_repo, "branch", "-D", "scratch-one")
        assert result.returncode == 0
        assert installed_fence().drain() == []
