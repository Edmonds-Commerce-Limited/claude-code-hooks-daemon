"""Every printed branch-cleanup remediation command survives a shell round trip.

The commands ``delete-branch``, ``cleanup_after_merge`` and the branch stop guard
print are pasted into a shell by a human or an agent. A worktree path with a space
(common under ``~/My Projects``) or a branch name with an apostrophe
(``fix/don't-retry``, a valid ref name) must reach git as ONE argument each, so
``shlex.split`` of the printed command must give back the original arguments.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from shlex import split as shlex_split

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_inventory
from claude_code_hooks_daemon.core.branch_cleanup import cleanup_after_merge
from claude_code_hooks_daemon.core.branch_stop_guard import _merged_commands
from claude_code_hooks_daemon.daemon.branch_safety import REFUSAL_WORKTREE, delete_branches
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout

_NAME = "fix/don't-retry"
_CONFIG = BranchesConfig(default="main")
_BACKTICKED = re.compile(r"`([^`]*)`")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def spaced(tmp_path: Path) -> tuple[Path, Path]:
    """``(repo, worktree)``: ``_NAME`` is merged into main and held by a worktree
    whose path contains a space."""
    root = tmp_path / "My Projects"
    remote = root / "remote.git"
    repo = root / "app"
    remote.mkdir(parents=True)
    repo.mkdir()
    _git(remote, "init", "-q", "--bare", "-b", "main")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "remote", "set-head", "origin", "main")
    _git(repo, "branch", _NAME)
    tree = root / "work trees" / "dont retry"
    _git(repo, "worktree", "add", "-q", str(tree), _NAME)
    # A branch with no commit of its own reads as just created and is kept, so the
    # branch gets its own commit and is then merged.
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", _NAME)
    _git(repo, "push", "-q", "origin", "main")
    return repo, tree


def _is_wrapper_call(argv: list[str], *tail: str) -> bool:
    return argv[0].endswith("hooks-daemon") and argv[1:] == list(tail)


class TestDeleteBranchWorktreeStep:
    def test_the_linked_worktree_step_round_trips(self, spaced: tuple[Path, Path]) -> None:
        repo, tree = spaced
        report = delete_branches(repo, [_NAME], protected_ref="main", dry_run=True)
        (verdict,) = report.classifications
        assert verdict.refusal == REFUSAL_WORKTREE
        reap, rerun = _BACKTICKED.findall(verdict.detail)
        assert _is_wrapper_call(
            shlex_split(reap), "worktree-reap", "--reap", "--whole", "--only", tree.name
        )
        assert "permanently deletes" not in verdict.detail
        assert _is_wrapper_call(shlex_split(rerun), "delete-branch", _NAME)

    def test_the_main_checkout_rerun_round_trips(self, spaced: tuple[Path, Path]) -> None:
        repo, tree = spaced
        _git(repo, "worktree", "remove", str(tree))
        _git(repo, "switch", "-q", _NAME)
        linked = repo.parent / "main tree"
        _git(repo, "worktree", "add", "-q", str(linked), "main")
        report = delete_branches(linked, [_NAME], protected_ref="main", dry_run=True)
        (rerun,) = _BACKTICKED.findall(report.classifications[0].detail)
        assert _is_wrapper_call(shlex_split(rerun), "delete-branch", _NAME)


class TestCleanupAfterMergeCommands:
    def test_the_held_branch_commands_round_trip(self, spaced: tuple[Path, Path]) -> None:
        repo, tree = spaced
        report = cleanup_after_merge(repo, [_NAME], config=_CONFIG, target="main", mode="act")
        remove, delete = report.commands[:2]
        assert shlex_split(remove) == ["git", "worktree", "remove", str(tree)]
        assert _is_wrapper_call(
            shlex_split(delete), "delete-branch", _NAME, "--protected-ref", "main"
        )

    def test_the_advised_delete_round_trips(self, spaced: tuple[Path, Path]) -> None:
        repo, tree = spaced
        _git(repo, "worktree", "remove", str(tree))
        report = cleanup_after_merge(repo, [_NAME], config=_CONFIG, target="main", mode="advise")
        assert _is_wrapper_call(
            shlex_split(report.commands[0]), "delete-branch", _NAME, "--protected-ref", "main"
        )

    def test_a_merged_delete_reports_one_line_and_no_restore_command(
        self, spaced: tuple[Path, Path]
    ) -> None:
        repo, tree = spaced
        _git(repo, "worktree", "remove", str(tree))
        tip = _git(repo, "rev-parse", f"refs/heads/{_NAME}")
        report = cleanup_after_merge(repo, [_NAME], config=_CONFIG, target="main", mode="act")
        assert report.deleted == (_NAME,), report.skipped
        assert report.commands == (f"{_NAME} at {tip[:12]}, held by origin/main",)

    def test_the_restore_line_of_a_non_merged_delete_round_trips(
        self, spaced: tuple[Path, Path]
    ) -> None:
        repo, tree = spaced
        _git(repo, "worktree", "remove", str(tree))
        name = "fix/don't-pe"
        _git(repo, "switch", "-q", "-c", name, "main")
        (repo / "pe.txt").write_text("pe\n", encoding="utf-8")
        _git(repo, "add", "pe.txt")
        _git(repo, "commit", "-q", "-m", "pe")
        tip = _git(repo, "rev-parse", "HEAD")
        _git(repo, "switch", "-q", "main")
        # Main moves on first, so the cherry-pick is a new commit with the same patch.
        (repo / "b.txt").write_text("b\n", encoding="utf-8")
        _git(repo, "add", "b.txt")
        _git(repo, "commit", "-q", "-m", "main moves on")
        _git(repo, "cherry-pick", tip)
        # Only ancestry proves a delete: a patch-equivalent copy on main is not merged.
        refused = delete_branches(repo, [name], protected_ref="main")
        assert refused.deleted == ()
        assert refused.blockers and name in refused.blockers[0]
        assert _git(repo, "rev-parse", f"refs/heads/{name}") == tip
        # A live remote holder (a release line) containing the tip does prove it, and that
        # delete is not a merged tier, so it prints a restore command that must round-trip.
        _git(repo, "push", "-q", "origin", f"{tip}:refs/heads/release/1.0")
        report = delete_branches(repo, [name], protected_ref="main", remote="origin")
        assert report.deleted == (name,), report.blockers
        assert ["git", "branch", name, tip] in [shlex_split(c) for c in report.restore_commands]


class TestStopGuardMergedCommands:
    def test_every_merged_command_round_trips(self, spaced: tuple[Path, Path]) -> None:
        repo, tree = spaced
        _git(repo, "push", "-q", "origin", _NAME)
        record = branch_inventory.build_inventory(repo, _CONFIG).records[_NAME]
        assert record.worktree is not None
        commands = [shlex_split(c) for c in _merged_commands(record)]
        assert commands[0] == ["git", "worktree", "remove", str(record.worktree)]
        assert _is_wrapper_call(commands[1], "delete-branch", _NAME)
        assert _is_wrapper_call(commands[2], "delete-branch", "--remote-only", _NAME)
        assert len(commands) == 3
        assert Path(record.worktree).resolve() == tree.resolve()
