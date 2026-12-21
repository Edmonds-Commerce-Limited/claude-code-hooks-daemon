"""The goal ledger retires a plan the default branch has finished (GitHub #1008).

A checkout that is behind the default branch (a shared main checkout that may
not fast-forward) still reads a plan as In Progress in its working tree after
the default branch has marked it Complete and archived it. The ledger consults
the remote-tracking ref of the default branch so that plan stops being owed.
All of it fails open: no remote-tracking ref or a git failure leaves the
working-tree verdict alone.
"""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import git_sync, goal_ledger
from claude_code_hooks_daemon.utils.goal_ledger import LEDGER_FILENAME, GoalLedger

_PLAN = "00100"
_SESSION = "sess-1"
_REL_PLAN_DIR = Path("CLAUDE") / "Plan"
_FOLDER = f"{_PLAN}-example-plan"
_IN_PROGRESS = "In Progress"
_COMPLETE = "Complete"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def _write_plan(folder: Path, status: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PLAN.md").write_text(
        f"# Plan {_PLAN}: example plan\n\n**Status**: {status}\n", encoding="utf-8"
    )


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    """A bare remote seeded with one In Progress plan, and clones A and B of it."""
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    _git(seed, "init", "-q", "-b", "main")
    _write_plan(seed / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)
    _commit_all(seed, "seed")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-q", "origin", "main")
    clone_a = tmp_path / "a"
    clone_b = tmp_path / "b"
    _git(tmp_path, "clone", "-q", str(remote), str(clone_a))
    _git(tmp_path, "clone", "-q", str(remote), str(clone_b))
    return clone_a, clone_b


def _ledger_with_plan(clone: Path, tmp_path: Path) -> GoalLedger:
    ledger = GoalLedger(tmp_path / LEDGER_FILENAME)
    ledger.record_emission(_SESSION, _PLAN, "goal", clone / _REL_PLAN_DIR)
    return ledger


def _publish_from_b(clone_b: Path, *, archive: bool, status: str) -> None:
    plan_root = clone_b / _REL_PLAN_DIR
    if archive:
        (plan_root / "Completed").mkdir()
        _git(clone_b, "mv", str(plan_root / _FOLDER), str(plan_root / "Completed" / _FOLDER))
        _write_plan(plan_root / "Completed" / _FOLDER, status)
    else:
        _write_plan(plan_root / _FOLDER, status)
    _commit_all(clone_b, "finish plan")
    _git(clone_b, "push", "-q", "origin", "main")


class TestLedgerReadsDefaultBranch:
    def test_plan_archived_on_default_branch_retires(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, clone_b = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _publish_from_b(clone_b, archive=True, status=_COMPLETE)
        _git(clone_a, "fetch", "-q", "origin")
        plan_dir = clone_a / _REL_PLAN_DIR
        # The working tree is behind: it still shows the plan In Progress.
        assert (plan_dir / _FOLDER / "PLAN.md").read_text(encoding="utf-8").count(_IN_PROGRESS)

        assert ledger.live_plan_numbers(plan_dir) == []
        assert ledger.entries()[0].retired_at is not None

    def test_plan_complete_in_place_on_default_branch_retires(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, clone_b = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _publish_from_b(clone_b, archive=False, status=_COMPLETE)
        _git(clone_a, "fetch", "-q", "origin")

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == []

    def test_plan_still_in_progress_on_default_branch_stays_live(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, _ = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _git(clone_a, "fetch", "-q", "origin")

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]

    def test_plan_absent_from_default_branch_stays_live(self, tmp_path: Path) -> None:
        """A plan only the working tree knows (not pushed yet) is not retired."""
        remote = tmp_path / "remote.git"
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
        _git(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("x\n", encoding="utf-8")
        _commit_all(repo, "seed")
        _git(repo, "remote", "add", "origin", str(remote))
        _git(repo, "push", "-q", "-u", "origin", "main")
        _write_plan(repo / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)
        ledger = _ledger_with_plan(repo, tmp_path)

        assert ledger.live_plan_numbers(repo / _REL_PLAN_DIR) == [_PLAN]

    def test_no_remote_tracking_ref_leaves_working_tree_verdict(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _write_plan(repo / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)
        _commit_all(repo, "seed")
        ledger = _ledger_with_plan(repo, tmp_path)

        assert ledger.live_plan_numbers(repo / _REL_PLAN_DIR) == [_PLAN]

    def test_git_failure_leaves_working_tree_verdict(
        self,
        clones: tuple[Path, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clone_a, clone_b = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _publish_from_b(clone_b, archive=True, status=_COMPLETE)
        _git(clone_a, "fetch", "-q", "origin")

        def failing_git(
            cwd: Path, *args: str, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 128, stdout="", stderr="boom")

        monkeypatch.setattr(goal_ledger, "run_git", failing_git)
        monkeypatch.setattr(git_sync, "run_git", failing_git)

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]

    def test_complete_locally_and_in_progress_on_default_branch_stays_retired(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, _ = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _write_plan(clone_a / _REL_PLAN_DIR / _FOLDER, _COMPLETE)

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == []


_NOT_STARTED = "Not Started"


class TestRefBehindWorkingTree:
    """The ref overrides only when the checkout is behind it for that plan."""

    def _pull_state(self, clones: tuple[Path, Path], status: str) -> Path:
        clone_a, clone_b = clones
        _publish_from_b(clone_b, archive=False, status=status)
        _git(clone_a, "pull", "-q", "--ff-only", "origin", "main")
        return clone_a

    def test_started_locally_not_pushed_stays_live(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a = self._pull_state(clones, _NOT_STARTED)
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _write_plan(clone_a / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]

    def test_reopened_locally_not_pushed_stays_live_and_unretired(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a = self._pull_state(clones, _COMPLETE)
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _write_plan(clone_a / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]
        assert ledger.entries()[0].retired_at is None

    def test_committed_but_unpushed_in_progress_stays_live(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a = self._pull_state(clones, _COMPLETE)
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _write_plan(clone_a / _REL_PLAN_DIR / _FOLDER, _IN_PROGRESS)
        _commit_all(clone_a, "reopen")

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]

    def test_behind_but_local_plan_edited_stays_live(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, clone_b = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _publish_from_b(clone_b, archive=False, status=_COMPLETE)
        _git(clone_a, "fetch", "-q", "origin")
        plan_md = clone_a / _REL_PLAN_DIR / _FOLDER / "PLAN.md"
        plan_md.write_text(plan_md.read_text(encoding="utf-8") + "\nnotes\n", encoding="utf-8")

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]

    def test_ref_not_started_while_local_in_progress_stays_live(
        self, clones: tuple[Path, Path], tmp_path: Path
    ) -> None:
        clone_a, clone_b = clones
        ledger = _ledger_with_plan(clone_a, tmp_path)
        _publish_from_b(clone_b, archive=False, status=_NOT_STARTED)
        _git(clone_a, "fetch", "-q", "origin")

        assert ledger.live_plan_numbers(clone_a / _REL_PLAN_DIR) == [_PLAN]
