"""WorktreeCreate under host load: a timed-out add is undone cleanly and says why."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    BranchCapError,
    WorktreeCreateHandler,
    _WorktreeAddError,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT
from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git
from claude_code_hooks_daemon.utils.worktree_seeding import SeedPlacementError, WorktreeSeedError

_HANDLER_MODULE = "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler"
_LOADAVG = "claude_code_hooks_daemon.utils.load_scaling.os.getloadavg"

_RunGit = Callable[..., "subprocess.CompletedProcess[str]"]


def _tip(repo: Path) -> str:
    """The commit a branch made from HEAD starts at."""
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    (root / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True)
    return root


def _timed_out_add(cwd: Path, *args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    """Stand in for git killed part-way through populating a checkout."""
    if args[:2] == ("worktree", "add"):
        target = Path(args[-1])
        target.mkdir(parents=True)
        (target / "partial.txt").write_text("x", encoding="utf-8")
        return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
    return real_run_git(cwd, *args, timeout=timeout)


def _recording_failure(budgets: list[float]) -> _RunGit:
    def record(cwd: Path, *args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "add"):
            budgets.append(timeout)
        return subprocess.CompletedProcess(["git", *args], 1, "", "boom")

    return record


class TestAddBudgetFollowsHostLoad:
    def test_a_heavily_loaded_host_gets_the_ceiling(self, repo: Path) -> None:
        budgets: list[float] = []
        with (
            patch(f"{_HANDLER_MODULE}.run_git", side_effect=_recording_failure(budgets)),
            patch(_LOADAVG, return_value=(700.0, 700.0, 700.0)),
            pytest.raises(subprocess.CalledProcessError),
        ):
            WorktreeCreateHandler._git_worktree_add(str(repo), repo / "w", "b")
        assert budgets == [Timeout.GIT_WORKTREE_ADD_MAX]

    def test_an_idle_host_keeps_the_base_budget(self, repo: Path) -> None:
        budgets: list[float] = []
        with (
            patch(f"{_HANDLER_MODULE}.run_git", side_effect=_recording_failure(budgets)),
            patch(_LOADAVG, return_value=(0.1, 0.1, 0.1)),
            pytest.raises(subprocess.CalledProcessError),
        ):
            WorktreeCreateHandler._git_worktree_add(str(repo), repo / "w", "b")
        assert budgets == [Timeout.GIT_WORKTREE]


class TestTimedOutAdd:
    def _run(self, repo: Path) -> tuple[Path, subprocess.CalledProcessError]:
        path = repo / ".claude" / "worktrees" / "w"
        path.parent.mkdir(parents=True)
        with (
            patch(f"{_HANDLER_MODULE}.run_git", side_effect=_timed_out_add),
            pytest.raises(subprocess.CalledProcessError) as excinfo,
        ):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")
        return path, excinfo.value

    def test_leaves_no_directory_and_no_branch(self, repo: Path) -> None:
        path, error = self._run(repo)
        assert not path.exists()
        branches = subprocess.run(
            ["git", "-C", str(repo), "branch", "--format=%(refname:short)"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
        assert "wb" not in branches
        assert "worktree left behind" not in str(error)

    def test_the_error_names_the_timeout_the_load_and_the_retry(self, repo: Path) -> None:
        _, error = self._run(repo)
        text = str(error)
        assert "timed out" in text
        assert "load average" in text
        assert "retry" in text
        assert isinstance(error, _WorktreeAddError)
        assert error.deny_detail == text

    def test_the_timeout_is_logged_with_the_load_average(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING"):
            self._run(repo)
        assert any(
            "timed out" in r.getMessage() and "load average" in r.getMessage()
            for r in caplog.records
        )


class _AddScript:
    """A ``run_git`` stand-in whose Nth ``worktree add`` follows a script.

    Each entry is ``"timeout"`` (killed part-way, leaving a partial directory),
    ``"error"`` (git refuses) or ``"real"`` (the real add). The load average
    reads ``loads[n]`` for the Nth add, so a test can make the host busy for
    the first attempt and idle for the retry.
    """

    def __init__(self, script: list[str], loads: list[float]) -> None:
        self.script = script
        self.loads = loads
        self.budgets: list[float] = []
        self.load = loads[0]

    def loadavg(self) -> tuple[float, float, float]:
        return (self.load, self.load, self.load)

    def __call__(
        self, cwd: Path, *args: str, timeout: float = 5.0
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] != ("worktree", "add"):
            return real_run_git(cwd, *args, timeout=timeout)
        attempt = len(self.budgets)
        self.budgets.append(timeout)
        if attempt + 1 < len(self.loads):
            self.load = self.loads[attempt + 1]
        step = self.script[attempt]
        if step == "real":
            return real_run_git(cwd, *args, timeout=timeout)
        if step == "error":
            return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: refused")
        return _timed_out_add(cwd, *args, timeout=timeout)


def _add_with(
    repo: Path,
    script: _AddScript,
    *,
    base: float = Timeout.GIT_WORKTREE,
    ceiling: float = Timeout.GIT_WORKTREE_ADD_MAX,
) -> tuple[Path, subprocess.CalledProcessError | None]:
    path = repo / ".claude" / "worktrees" / "w"
    path.parent.mkdir(parents=True)
    raised: subprocess.CalledProcessError | None = None
    with (
        patch(f"{_HANDLER_MODULE}.run_git", side_effect=script),
        patch(_LOADAVG, side_effect=script.loadavg),
    ):
        try:
            WorktreeCreateHandler._git_worktree_add(
                str(repo), path, "wb", base=base, ceiling=ceiling
            )
        except subprocess.CalledProcessError as exc:
            raised = exc
    return path, raised


class TestOneRetryOfATimedOutAdd:
    def test_a_timeout_is_retried_once_and_the_retry_can_succeed(self, repo: Path) -> None:
        script = _AddScript(["timeout", "real"], [0.1, 0.1])
        path, error = _add_with(repo, script)
        assert error is None
        assert len(script.budgets) == 2
        assert (path / "README.md").is_file()

    def test_the_retry_budget_comes_from_a_fresh_load_reading(self, repo: Path) -> None:
        script = _AddScript(["timeout", "real"], [700.0, 0.1])
        _add_with(repo, script)
        assert script.budgets == [Timeout.GIT_WORKTREE_ADD_MAX, Timeout.GIT_WORKTREE]

    def test_the_failed_attempt_is_undone_before_the_retry(self, repo: Path) -> None:
        seen: list[bool] = []

        class Probe(_AddScript):
            def __call__(
                self, cwd: Path, *args: str, timeout: float = 5.0
            ) -> subprocess.CompletedProcess[str]:
                if args[:2] == ("worktree", "add") and self.budgets:
                    seen.append((Path(args[-1]) / "partial.txt").exists())
                return super().__call__(cwd, *args, timeout=timeout)

        _add_with(repo, Probe(["timeout", "real"], [0.1, 0.1]))
        assert seen == [False]

    def test_another_git_error_is_never_retried(self, repo: Path) -> None:
        script = _AddScript(["error", "real"], [0.1, 0.1])
        _, error = _add_with(repo, script)
        assert error is not None
        assert len(script.budgets) == 1
        assert "retry was already made" not in str(error)

    def test_a_timeout_whose_undo_left_something_behind_is_not_retried(self, repo: Path) -> None:
        script = _AddScript(["timeout", "real"], [0.1, 0.1])
        with patch(f"{_HANDLER_MODULE}.shutil.rmtree", side_effect=OSError("busy")):
            _, error = _add_with(repo, script)
        assert error is not None
        assert len(script.budgets) == 1
        assert "left behind" in str(error)

    def test_two_timeouts_deny_saying_one_retry_was_already_made(self, repo: Path) -> None:
        script = _AddScript(["timeout", "timeout"], [0.1, 0.1])
        path, error = _add_with(repo, script)
        assert error is not None
        assert len(script.budgets) == 2
        assert "one automatic retry was already made" in str(error)
        assert "timed out" in str(error)
        assert not path.exists()

    def test_a_retry_that_fails_otherwise_still_says_it_was_made(self, repo: Path) -> None:
        script = _AddScript(["timeout", "error"], [0.1, 0.1])
        _, error = _add_with(repo, script)
        assert error is not None
        assert "one automatic retry was already made" in str(error)
        assert "refused" in str(error)


class TestAddBudgetOptions:
    def test_defaults_equal_the_constants(self) -> None:
        handler = WorktreeCreateHandler()
        assert handler._add_base_seconds == Timeout.GIT_WORKTREE
        assert handler._add_ceiling_seconds == Timeout.GIT_WORKTREE_ADD_MAX

    def test_the_configured_base_and_ceiling_are_used(self, repo: Path) -> None:
        busy = _AddScript(["error"], [700.0])
        _add_with(repo, busy, base=7, ceiling=9)
        assert busy.budgets == [9]

    def test_the_configured_base_is_used_on_an_idle_host(self, repo: Path) -> None:
        idle = _AddScript(["error"], [0.1])
        _add_with(repo, idle, base=7, ceiling=9)
        assert idle.budgets == [7]

    def test_handle_passes_its_options_to_the_add(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        handler._add_base_seconds = 11
        handler._add_ceiling_seconds = 13
        with (
            patch.object(WorktreeCreateHandler, "_git_worktree_add") as add,
            patch.object(WorktreeCreateHandler, "_judge_branch_cap"),
            patch(f"{_HANDLER_MODULE}.write_creator"),
        ):
            handler.handle({"cwd": str(repo), "name": "x", "prompt_id": "p", "session_id": "s"})
        assert add.call_args.kwargs == {"base": 11, "ceiling": 13, "start_point": None}

    @pytest.mark.parametrize(
        ("options", "bad_keys"),
        [
            ({}, set()),
            ({"add_base_seconds": 10, "add_ceiling_seconds": 60}, set()),
            ({"add_base_seconds": 0}, {"add_base_seconds"}),
            ({"add_ceiling_seconds": -5}, {"add_ceiling_seconds"}),
            ({"add_base_seconds": "30"}, {"add_base_seconds"}),
            ({"add_base_seconds": True}, {"add_base_seconds"}),
            ({"add_base_seconds": 90, "add_ceiling_seconds": 60}, {"add_base_seconds"}),
            ({"add_ceiling_seconds": 10}, {"add_ceiling_seconds"}),
            ({"add_base_seconds": 500}, {"add_base_seconds"}),
            ({"add_ceiling_seconds": Timeout.GIT_WORKTREE_ADD_MAX + 1}, {"add_ceiling_seconds"}),
        ],
    )
    def test_validation(self, options: dict[str, object], bad_keys: set[str]) -> None:
        assert set(WorktreeCreateHandler.validate_options(options)) == bad_keys


class TestUnregisteredPartialDirectory:
    """git does not know a half-made checkout, so the handler deletes the one it created."""

    def test_is_removed(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        path.mkdir(parents=True)
        (path / "partial.txt").write_text("x", encoding="utf-8")

        assert (
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo)) == ""
        )
        assert not path.exists()

    def test_a_directory_git_still_owns_is_never_deleted(self, repo: Path) -> None:
        """T-4: the debris rule is 'git no longer owns it'; a registered worktree is not debris."""
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )

        def remove_refused(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[2:4] == ("worktree", "remove"):
                return subprocess.CompletedProcess(["git", *args], 1, "", "refused")
            return real_run_git(cwd, *args, timeout=timeout)

        with patch(f"{_HANDLER_MODULE}.run_git", side_effect=remove_refused):
            left = WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))

        assert (path / "README.md").is_file()
        assert str(path) in left

    def test_a_directory_whose_ownership_cannot_be_read_is_not_deleted(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        path.mkdir(parents=True)
        (path / "partial.txt").write_text("x", encoding="utf-8")

        def list_fails(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "list"):
                return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
            return real_run_git(cwd, *args, timeout=timeout)

        with patch(f"{_HANDLER_MODULE}.run_git", side_effect=list_fails):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))

        assert (path / "partial.txt").is_file()

    def test_one_that_cannot_be_deleted_is_named_as_left_behind(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        path.mkdir(parents=True)
        with patch(f"{_HANDLER_MODULE}.shutil.rmtree", side_effect=OSError("busy")):
            left = WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))
        assert str(path) in left

    def test_a_directory_that_existed_before_the_add_is_never_deleted(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        path.mkdir(parents=True)
        (path / "hand-written.txt").write_text("mine", encoding="utf-8")

        left = WorktreeCreateHandler._undo_failed_add(
            str(repo), path, "wb", False, _tip(repo), directory_preexisted=True
        )

        assert (path / "hand-written.txt").read_text(encoding="utf-8") == "mine"
        assert str(path) in left

    def test_a_failed_add_into_an_unregistered_existing_directory_keeps_it(
        self, repo: Path
    ) -> None:
        """git refuses a non-empty path, and the undo of that refusal must not delete it."""
        path = repo / ".claude" / "worktrees" / "w"
        path.mkdir(parents=True)
        (path / "hand-written.txt").write_text("mine", encoding="utf-8")

        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")

        assert (path / "hand-written.txt").read_text(encoding="utf-8") == "mine"

    def test_a_directory_made_by_the_add_itself_is_still_cleared(self, repo: Path) -> None:
        """The control: a path that was absent before the add is debris once it fails."""
        path = repo / ".claude" / "worktrees" / "w"
        path.parent.mkdir(parents=True)
        with (
            patch(f"{_HANDLER_MODULE}.run_git", side_effect=_timed_out_add),
            pytest.raises(subprocess.CalledProcessError),
        ):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")
        assert not path.exists()

    def test_a_missing_directory_is_not_an_error(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "never-made"
        assert (
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo)) == ""
        )


class TestForcedUndoRechecksOwnership:
    """The forced removal runs only after the plain one failed, and only for a proven registration."""

    def test_a_registration_added_after_a_successful_plain_remove_is_not_forced(
        self, repo: Path
    ) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )
        tip = _tip(repo)
        forced: list[tuple[str, ...]] = []

        def remove_then_other_adds(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            result = real_run_git(cwd, *args, timeout=timeout)
            if args[2:4] == ("worktree", "remove"):
                if "--force" in args:
                    forced.append(args)
                else:
                    subprocess.run(
                        ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "other", str(path)],
                        check=True,
                    )
                    (path / "work.txt").write_text("uncommitted", encoding="utf-8")
            return result

        with patch(f"{_HANDLER_MODULE}.run_git", side_effect=remove_then_other_adds):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, tip)

        assert forced == []
        assert (path / "work.txt").is_file()

    def test_ownership_lost_between_the_plain_and_the_forced_remove_blocks_force(
        self, repo: Path
    ) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )
        forced: list[tuple[str, ...]] = []

        def remove_refused(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[2:4] == ("worktree", "remove"):
                if "--force" in args:
                    forced.append(args)
                return subprocess.CompletedProcess(["git", *args], 1, "", "refused")
            return real_run_git(cwd, *args, timeout=timeout)

        with (
            patch(f"{_HANDLER_MODULE}.run_git", side_effect=remove_refused),
            patch.object(WorktreeCreateHandler, "_owns_registration", side_effect=[True, False]),
        ):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))

        assert forced == []

    def test_a_re_registration_at_the_same_path_and_commit_without_the_token_is_not_forced(
        self, repo: Path
    ) -> None:
        """The plain remove drops our registration then reports a failure (a timeout); another
        add at the same path from the same commit registers a worktree this run never marked."""
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )
        forced: list[tuple[str, ...]] = []

        def dropped_then_replaced(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[2:4] == ("worktree", "remove"):
                if "--force" in args:
                    forced.append(args)
                    return real_run_git(cwd, *args, timeout=timeout)
                real_run_git(cwd, *args, timeout=timeout)
                subprocess.run(
                    ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "other", str(path)],
                    check=True,
                )
                (path / "work.txt").write_text("uncommitted", encoding="utf-8")
                return subprocess.CompletedProcess(["git", *args], 1, "", "timed out")
            return real_run_git(cwd, *args, timeout=timeout)

        with patch(f"{_HANDLER_MODULE}.run_git", side_effect=dropped_then_replaced):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))

        assert forced == []
        assert (path / "work.txt").is_file()

    def test_the_token_is_gone_once_the_worktree_is_removed(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )
        WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))
        assert not path.exists()
        admin = repo / ".git" / "worktrees"
        assert not admin.exists() or not any(admin.rglob("*undo*"))

    def test_a_refused_plain_remove_is_forced_while_ownership_holds(self, repo: Path) -> None:
        path = repo / ".claude" / "worktrees" / "w"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wb", str(path)], check=True
        )

        def plain_refused(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[2:4] == ("worktree", "remove") and "--force" not in args:
                return subprocess.CompletedProcess(["git", *args], 1, "", "refused")
            return real_run_git(cwd, *args, timeout=timeout)

        with patch(f"{_HANDLER_MODULE}.run_git", side_effect=plain_refused):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", False, _tip(repo))

        assert not path.exists()


_REFUSAL_TEXT = (
    "seed entry #1: it links a protected path, and the config committed on the default "
    "branch does not list it; nothing was placed"
)


def _worktrees(repo: Path) -> list[str]:
    return subprocess.run(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()


class TestDeliberateRefusalIsNotACrash:
    """A refusal the handler chose reaches the agent in its own words (issue 462)."""

    @pytest.fixture(params=[False, True], ids=["non-strict", "strict"])
    def strict(self, request: pytest.FixtureRequest) -> bool:
        return bool(request.param)

    @staticmethod
    def _execute(repo: Path, strict: bool) -> tuple[Decision, str]:
        chain = HandlerChain()
        chain.add(WorktreeCreateHandler())
        result = chain.execute({"cwd": str(repo), "name": "w"}, strict_mode=strict)
        return result.result.decision, str(result.result.reason)

    def test_an_uncommitted_protected_link_refusal_is_quoted_without_crash_wording(
        self, repo: Path, strict: bool
    ) -> None:
        with patch(
            f"{_HANDLER_MODULE}.refuse_uncommitted_protected_links",
            side_effect=WorktreeSeedError(_REFUSAL_TEXT),
        ):
            decision, reason = self._execute(repo, strict)
        assert decision == Decision.DENY
        assert "BLOCKED [R-WORKTREE-CREATE-REFUSED]" in reason
        assert _REFUSAL_TEXT in reason
        assert "crashed" not in reason

    def test_a_refusal_logs_no_exception(
        self, repo: Path, strict: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch(
                f"{_HANDLER_MODULE}.validate_seed_sources",
                side_effect=WorktreeSeedError("seed entry #1: absent"),
            ),
            caplog.at_level("ERROR"),
        ):
            self._execute(repo, strict)
        assert "raised exception" not in caplog.text

    def test_an_unusable_source_refusal_is_quoted_and_creates_nothing(
        self, repo: Path, strict: bool
    ) -> None:
        with patch(
            f"{_HANDLER_MODULE}.validate_seed_sources",
            side_effect=WorktreeSeedError("seed entry #1: absent"),
        ):
            decision, reason = self._execute(repo, strict)
        assert decision == Decision.DENY
        assert "seed entry #1: absent" in reason
        records = [line for line in _worktrees(repo) if line.startswith("worktree ")]
        assert len(records) == 1  # the main checkout only
        assert not (repo / ".claude" / "worktrees").exists()

    def test_a_placement_failure_removes_the_worktree_and_says_so(
        self, repo: Path, strict: bool
    ) -> None:
        with patch(
            f"{_HANDLER_MODULE}.seed_worktree",
            side_effect=SeedPlacementError("seed entry #1 could not be placed", []),
        ):
            decision, reason = self._execute(repo, strict)
        assert decision == Decision.DENY
        assert "seed entry #1 could not be placed" in reason
        assert "removed" in reason
        assert not any(p.is_dir() for p in (repo / ".claude" / "worktrees").glob("*"))
        branches = subprocess.run(
            ["git", "-C", str(repo), "branch", "--format=%(refname:short)"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
        assert len(branches) == 1

    def test_the_branch_cap_refusal_is_not_a_crash_either(self, repo: Path, strict: bool) -> None:
        with patch.object(
            WorktreeCreateHandler,
            "_judge_branch_cap",
            side_effect=BranchCapError("cap reached"),
        ):
            decision, reason = self._execute(repo, strict)
        assert decision == Decision.DENY
        assert "BLOCKED [R-WORKTREE-CREATE-REFUSED]" in reason
        assert "cap reached" in reason
        assert "crashed" not in reason

    def test_a_real_crash_still_reads_as_a_crash(self, repo: Path) -> None:
        with patch.object(WorktreeCreateHandler, "_seed_entries", side_effect=ValueError("boom")):
            decision, reason = self._execute(repo, True)
        assert decision == Decision.DENY
        assert "crashed" in reason

    def test_a_real_crash_in_non_strict_mode_gives_no_path_and_is_no_refusal(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        chain = HandlerChain()
        chain.add(WorktreeCreateHandler())
        with (
            patch.object(WorktreeCreateHandler, "_seed_entries", side_effect=ValueError("boom")),
            caplog.at_level("ERROR"),
        ):
            outcome = chain.execute({"cwd": str(repo), "name": "w"}, strict_mode=False)
        assert outcome.result.worktree_path is None
        assert outcome.result.rule != "R-WORKTREE-CREATE-REFUSED"
        assert "R-WORKTREE-CREATE-REFUSED" not in str(outcome.result.reason)
        assert "raised exception" in caplog.text  # logged as a crash, not chosen
        assert not (repo / ".claude" / "worktrees").exists()


class TestChainDenyNamesTheCause:
    def test_a_crash_with_a_deny_detail_puts_it_in_the_reason(self, repo: Path) -> None:
        class Boom(RuntimeError):
            deny_detail = "timed out under load; retry once it drops"

        chain = HandlerChain()
        chain.add(WorktreeCreateHandler())
        with patch.object(WorktreeCreateHandler, "handle", side_effect=Boom("x")):
            result = chain.execute({"cwd": str(repo)}, strict_mode=True)
        assert "timed out under load" in str(result.result.reason)
