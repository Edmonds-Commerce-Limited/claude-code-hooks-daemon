"""What every automatic worktree removal does with the ignored files of a done worktree.

A done worktree goes with every ignored file it holds, reports and environments alike, but
never within an hour of the last write to it: until then every file is there on every route.
The routes that judge content alone (the ``WorktreeRemove`` hook, a plain ``worktree-reap
--reap``) keep any worktree holding ignored files. A nested repository's commits survive
everywhere, and a symlink inside a worktree is never followed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep
from claude_code_hooks_daemon.core.branch_handover import (
    WORKTREE_GRACE_SECONDS,
    handed_over,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner, sweep_handed_over
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)
from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
    WorktreeRemoveHandler,
)

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-z"
_EVIDENCE = {
    "untracked/acceptance/only-copy.txt": "the only copy",
    "untracked/daemon-notes.md": "notes",
    "untracked/events-ledger.csv": "a,b",
}
_CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _quiet(tree: Path) -> None:
    """Nothing in ``tree`` was written for longer than any wait or grace."""
    then = time.time() - 30 * 3600
    for current, directories, names in os.walk(tree, topdown=False):
        for name in (*names, *directories):
            os.utime(Path(current) / name, (then, then), follow_symlinks=False)
    os.utime(tree, (then, then))


def _world(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    """(repo, worktree): ``agent-z`` is merged into the remote default, idle, holding ``files``."""
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text(
        "untracked/\n.claude/worktrees/\n.venv/\n__pycache__/\n", encoding="utf-8"
    )
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "remote", "add", "origin", str(bare))
    wt = repo / ".claude" / "worktrees" / _NAME
    _git(repo, "worktree", "add", "-q", "-b", _NAME, str(wt))
    (wt / "work.txt").write_text("done\n", encoding="utf-8")
    _git(wt, "add", "work.txt")
    _git(wt, "commit", "-q", "-m", "work")
    _git(repo, "merge", "-q", "--ff-only", _NAME)
    _git(repo, "push", "-q", "-u", "origin", "main")
    _git(repo, "remote", "set-head", "origin", "main")
    _git(repo, "fetch", "-q", "origin")
    _write(wt, files)
    # Idle: every stamp the grace reads is old.
    admin = Path(_git(wt, "rev-parse", "--absolute-git-dir"))
    long_ago = time.time() - 2 * WORKTREE_GRACE_SECONDS
    for stale in (wt, admin / "logs" / "HEAD", admin / "index", admin / "HEAD"):
        if stale.exists():
            os.utime(stale, (long_ago, long_ago))
    return repo, wt


def _nobody() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def _no_prs(_repo: Path) -> frozenset[str]:
    return frozenset()


def _sweep(repo: Path, wt: Path) -> None:
    sweep_handed_over(repo, _CONFIG, _no_prs, live_check=lambda _n, _t: None)


def _handover(repo: Path, wt: Path) -> None:
    found = handed_over(repo, _CONFIG, "main")
    remove_handed_over(repo, _CONFIG, "main", found, live_check=lambda _n, _t: None)


def _idle(repo: Path, wt: Path) -> None:
    reap_idle_agent_worktrees(repo, _CONFIG, "main", keep=(), process_cwds=_nobody)


def _clean(repo: Path, wt: Path) -> None:
    clean_sweep(repo, _CONFIG, dry_run=False, live_check=lambda _n, _t: None)


def _hook(repo: Path, wt: Path) -> None:
    handler = WorktreeRemoveHandler()
    handler.handle({"cwd": str(repo), "worktree_path": str(wt)})


def _reap(repo: Path, wt: Path) -> None:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=False
    )
    cmd_worktree_reap(args, age_fn=lambda _p: 999_999.0, process_cwds_fn=_nobody)


def _pool_pressure(repo: Path, wt: Path) -> None:
    """A prompt kicks the hygiene run; its real sweep is the automatic path."""
    handler = BranchPoolPressurePromptHandler()
    handler._branches = _CONFIG
    handler._project_root_override = repo
    handler._hygiene = HygieneRunner(
        sweep=lambda root, config: sweep_handed_over(
            root, config, _no_prs, live_check=lambda _n, _t: None
        ),
        record=lambda _repo: None,
        start=lambda job: job(),
    )
    handler.matches({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "hi"})


_ROUTES: dict[str, Callable[[Path, Path], None]] = {
    "sweep": _sweep,
    "handover": _handover,
    "idle": _idle,
    "clean_sweep": _clean,
    "worktree_remove_hook": _hook,
    "worktree_reap": _reap,
    "pool_pressure_prompt": _pool_pressure,
}


@pytest.mark.parametrize("route", sorted(_ROUTES))
class TestIgnoredFilesOfADoneWorktree:
    def test_reports_written_within_the_hour_survive(self, tmp_path: Path, route: str) -> None:
        repo, wt = _world(tmp_path, _EVIDENCE)
        _ROUTES[route](repo, wt)
        assert wt.is_dir()
        for relative, text in _EVIDENCE.items():
            assert (wt / relative).read_text(encoding="utf-8") == text

    def test_every_ignored_file_goes_with_a_worktree_quiet_for_an_hour(
        self, tmp_path: Path, route: str
    ) -> None:
        """A done worktree is done, whatever ignored files it holds.

        The clean sweep leaves a worktree under ``.claude/worktrees/`` to the idle route.
        """
        repo, wt = _world(tmp_path, {".venv/lib/x.py": "x", **_EVIDENCE})
        _quiet(wt)
        _ROUTES[route](repo, wt)
        assert wt.exists() is (route in {"clean_sweep", "worktree_reap", "worktree_remove_hook"})

    def test_a_nested_repository_with_an_unpushed_commit_survives(
        self, tmp_path: Path, route: str
    ) -> None:
        repo, wt = _world(tmp_path, {})
        nested = wt / ".venv" / "src" / "lib"
        nested.mkdir(parents=True)
        _git(nested, "init", "-q", "-b", "main")
        (nested / "only-copy.txt").write_text("unpushed\n", encoding="utf-8")
        _git(nested, "add", "only-copy.txt")
        _git(nested, "commit", "-q", "-m", "unpushed work")
        _quiet(wt)
        _ROUTES[route](repo, wt)
        assert (nested / "only-copy.txt").read_text(encoding="utf-8") == "unpushed\n"
        assert _git(nested, "log", "-1", "--format=%s") == "unpushed work"

    def test_a_worktree_with_no_ignored_file_is_removed_at_once(
        self, tmp_path: Path, route: str
    ) -> None:
        """The positive control; the clean sweep leaves ``.claude/worktrees/`` to the idle route."""
        repo, wt = _world(tmp_path, {})
        _ROUTES[route](repo, wt)
        assert wt.exists() is (route == "clean_sweep")

    def test_a_symlink_is_never_followed_by_a_delete(self, tmp_path: Path, route: str) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        repo, wt = _world(tmp_path, {".venv/lib/x.py": "x"})
        (wt / ".venv" / "escape").symlink_to(outside, target_is_directory=True)
        (wt / "untracked").mkdir(exist_ok=True)
        (wt / "untracked" / "link").symlink_to(outside, target_is_directory=True)
        _quiet(wt)
        _ROUTES[route](repo, wt)
        assert (outside / "precious.txt").read_text(encoding="utf-8") == "keep"
