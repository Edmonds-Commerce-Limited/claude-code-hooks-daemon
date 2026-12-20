"""A finished linked worktree's own scratch is disposed of, so it can be removed (GitHub #596).

Real git projects and real ``git worktree add`` worktrees. The disposal judges the worktree's
scratch with the sweep's verdicts (the TTL and the minimum age do not apply: the worktree is
finished), deletes only what is proven to hold no value, and leaves the worktree one a plain
``git worktree remove`` (no force) is allowed to take. Four shapes: the daemon's own session
marker alone, nested fixture repositories, a branch landed by cherry-pick, and an entry that
looks like a credentials store, which is deleted without being read or printed.
"""

from __future__ import annotations

import builtins
import io
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_cleanup import worktree_blockers
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.core.scratch_worktree_dispose import (
    DisposeResult,
    dispose_worktree_scratch,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.git_repo import run_git, worktree_remove_argv
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git

_SESSION_ID = "aaaaaaaa11112222"
_ELSEWHERE = {1: Path("/elsewhere")}


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _scratch(worktree: Path) -> Path:
    return worktree / "untracked" / "scratch"


def _session(worktree: Path) -> Path:
    """The daemon's own session directory in the worktree: its manifest and nothing else."""
    made = ensure_session_dir(
        _scratch(worktree),
        _SESSION_ID,
        now=datetime(2026, 12, 1, tzinfo=UTC),
        checkout=str(worktree),
        branch="topic",
    )
    return made.path


def _dispose(
    gp: GitProject,
    worktree: Path,
    *,
    dry_run: bool = False,
    cwds: dict[int, Path] | None = None,
) -> DisposeResult:
    return dispose_worktree_scratch(
        gp.project,
        worktree,
        dry_run=dry_run,
        process_cwds=lambda: cwds or _ELSEWHERE,
    )


def _line(result: DisposeResult, entry_part: str) -> str:
    return next(line.text for line in result.lines if entry_part in line.entry)


def guard_decision(project: Path, command: str) -> Decision:
    """What the destructive_git handler decides for ``command`` run from ``project``."""
    handler = DestructiveGitHandler()
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _plain_remove(gp: GitProject, worktree: Path) -> int:
    """The no-force removal the guard allows: the handler's own judgement, then git's."""
    assert worktree_blockers(worktree, ()) == ()
    command = f"git worktree remove {worktree}"
    assert guard_decision(gp.project, command) == Decision.ALLOW
    return run_git(gp.project, *worktree_remove_argv(worktree)).returncode


class TestTheSessionMarkerAlone:
    def test_a_worktree_holding_only_the_session_marker_can_then_be_removed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        assert (session / ".scratch-session.json").exists()
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not session.exists()
        assert _plain_remove(gp, worktree) == 0
        assert not worktree.exists()

    def test_a_dry_run_changes_nothing_and_says_what_would_go(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        result = _dispose(gp, worktree, dry_run=True)
        assert session.exists()
        assert not result.refused
        assert any("would" in line.text for line in result.lines)

    def test_a_session_directory_a_process_is_in_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        result = _dispose(gp, worktree, cwds={1: session})
        assert result.refused
        assert session.exists()

    def test_a_session_directory_with_a_keep_marker_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / ".scratch-keep").write_text("keep")
        result = _dispose(gp, worktree)
        assert result.refused
        assert session.exists()


class TestEntries:
    def test_a_young_disposable_entry_goes_though_its_ttl_has_not_passed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        log = _session(worktree) / "run" / "done.log"
        log.parent.mkdir()
        log.write_text("noise\n")
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not log.exists()
        assert _plain_remove(gp, worktree) == 0

    def test_work_that_is_not_proven_to_hold_no_value_is_kept_with_its_reason(
        self, gp: GitProject, worktree: Path
    ) -> None:
        draft = _session(worktree) / "draft.py"
        draft.write_text("def unfinished():\n    return 42\n")
        result = _dispose(gp, worktree)
        assert result.refused
        assert draft.exists()
        assert "uncertain" in _line(result, "draft.py").lower()
        assert any("untracked/scratch" in path for path in result.remaining)

    def test_an_entry_a_process_is_in_is_kept(self, gp: GitProject, worktree: Path) -> None:
        entry = _session(worktree) / "run"
        entry.mkdir()
        (entry / "a.log").write_text("noise\n")
        result = _dispose(gp, worktree, cwds={1: entry})
        assert result.refused
        assert (entry / "a.log").exists()

    def test_an_entry_with_a_keep_marker_is_kept(self, gp: GitProject, worktree: Path) -> None:
        entry = _session(worktree) / "run"
        entry.mkdir()
        (entry / "a.log").write_text("noise\n")
        (entry / ".scratch-keep").write_text("keep")
        result = _dispose(gp, worktree)
        assert result.refused
        assert (entry / "a.log").exists()

    def test_a_link_out_of_the_scratch_is_never_followed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        outside = gp.tree.outside_dummy("precious.txt", b"mine")
        entry = _session(worktree) / "run"
        entry.mkdir()
        (entry / "a.log").write_text("noise\n")
        (entry / "link").symlink_to(outside)
        _dispose(gp, worktree)
        assert outside.read_bytes() == b"mine"

    def test_the_main_checkouts_scratch_is_not_touched(
        self, gp: GitProject, worktree: Path
    ) -> None:
        mine = gp.tree.file("old/a.log", b"noise")
        log = _session(worktree) / "run" / "done.log"
        log.parent.mkdir()
        log.write_text("noise\n")
        _dispose(gp, worktree)
        assert mine.exists()

    def test_the_disposal_is_recorded_in_the_main_checkouts_event_file(
        self, gp: GitProject, worktree: Path
    ) -> None:
        log = _session(worktree) / "run" / "done.log"
        log.parent.mkdir()
        log.write_text("noise\n")
        _dispose(gp, worktree)
        events = gp.project / "untracked" / "scratch-disposal-events.jsonl"
        assert "worktree-dispose" in events.read_text()


class TestRefusals:
    def test_the_main_checkout_is_refused(self, gp: GitProject) -> None:
        mine = gp.tree.file("old/a.log", b"noise")
        result = _dispose(gp, gp.project)
        assert result.refused
        assert mine.exists()

    def test_a_directory_that_is_not_a_registered_worktree_is_refused(self, gp: GitProject) -> None:
        stranger = gp.tree.base / "stranger"
        (stranger / "untracked" / "scratch" / "old").mkdir(parents=True)
        (stranger / "untracked" / "scratch" / "old" / "a.log").write_text("noise")
        result = _dispose(gp, stranger)
        assert result.refused
        assert (stranger / "untracked" / "scratch" / "old" / "a.log").exists()

    def test_a_worktree_whose_scratch_root_is_a_link_is_refused(
        self, gp: GitProject, worktree: Path
    ) -> None:
        elsewhere = gp.tree.base / "elsewhere-scratch"
        elsewhere.mkdir()
        (elsewhere / "a.log").write_text("noise")
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "scratch").symlink_to(elsewhere)
        result = _dispose(gp, worktree)
        assert result.refused
        assert (elsewhere / "a.log").exists()

    def test_a_worktree_with_no_scratch_has_nothing_to_dispose(
        self, gp: GitProject, worktree: Path
    ) -> None:
        result = _dispose(gp, worktree)
        assert not result.refused
        assert result.lines == ()


class TestNestedFixtureRepositories:
    def _nest(self, worktree: Path, name: str) -> Path:
        path = _session(worktree) / name
        path.mkdir(parents=True)
        return path

    def test_a_nested_repository_with_no_commits_is_disposed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "fixture")
        git(nested, "init", "-q", "-b", "main")
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not nested.exists()
        assert _plain_remove(gp, worktree) == 0

    def test_a_nested_clone_whose_commits_are_all_the_projects_is_disposed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "clone")
        git(gp.tree.base, "clone", "-q", f"file://{gp.remote}", str(nested))
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not nested.exists()
        assert _plain_remove(gp, worktree) == 0

    def test_a_nested_repository_with_its_own_commit_is_kept_and_says_why(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "fixture")
        git(nested, "init", "-q", "-b", "main")
        commit_file(nested, "notes.txt", "mine only\n")
        result = _dispose(gp, worktree)
        assert result.refused
        assert (nested / "notes.txt").exists()
        text = _line(result, "fixture")
        assert text.startswith("kept")
        assert "commits of its own" in text
        assert "no project history holds" in text

    def test_a_nested_clone_with_a_commit_the_project_lacks_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "clone")
        git(gp.tree.base, "clone", "-q", f"file://{gp.remote}", str(nested))
        commit_file(nested, "extra.txt", "only here\n")
        result = _dispose(gp, worktree)
        assert result.refused
        assert (nested / "extra.txt").exists()


class TestCredentialsLookingEntries:
    _SECRET = "TOPSEKRIT-value-7f3a"

    def _server_run(self, worktree: Path) -> Path:
        run = _session(worktree) / "server-run"
        folder = run / "credentials"
        folder.mkdir(parents=True)
        (folder / "token.txt").write_text(self._SECRET)
        (run / "server.log").write_text("noise\n")
        return run

    def test_it_is_deleted_whole_and_the_worktree_can_then_be_removed(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = self._server_run(worktree)
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not run.exists()
        assert _plain_remove(gp, worktree) == 0

    def test_only_the_top_level_entry_is_named_never_a_path_inside_it(
        self, gp: GitProject, worktree: Path
    ) -> None:
        self._server_run(worktree)
        result = _dispose(gp, worktree)
        text = "\n".join(f"{line.entry} {line.text}" for line in result.lines)
        assert "server-run" in text
        assert "token.txt" not in text
        assert self._SECRET not in text

    def test_its_files_are_never_opened(
        self, gp: GitProject, worktree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._server_run(worktree)
        opened: list[str] = []
        real_open = builtins.open
        real_os_open = os.open

        def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        def spy_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            # The deletion opens DIRECTORIES to unlink their children; no file is ever read.
            if not flags & os.O_DIRECTORY:
                opened.append(str(path))
            return real_os_open(path, flags, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", spy_open)
        monkeypatch.setattr(io, "open", spy_open)
        monkeypatch.setattr(os, "open", spy_os_open)
        result = _dispose(gp, worktree)
        monkeypatch.undo()
        assert not result.refused
        assert not [path for path in opened if "token.txt" in path or "credentials" in path]

    def test_a_dry_run_names_it_and_deletes_nothing(self, gp: GitProject, worktree: Path) -> None:
        run = self._server_run(worktree)
        result = _dispose(gp, worktree, dry_run=True)
        assert run.exists()
        assert "token.txt" not in "\n".join(line.text for line in result.lines)

    def test_one_in_use_is_kept(self, gp: GitProject, worktree: Path) -> None:
        run = self._server_run(worktree)
        result = _dispose(gp, worktree, cwds={1: run})
        assert result.refused
        assert (run / "credentials" / "token.txt").exists()

    def test_one_with_a_keep_marker_is_kept(self, gp: GitProject, worktree: Path) -> None:
        run = self._server_run(worktree)
        (run / ".scratch-keep").write_text("keep")
        result = _dispose(gp, worktree)
        assert result.refused
        assert (run / "credentials" / "token.txt").exists()

    def test_a_protected_name_by_the_secret_guards_is_treated_alike(
        self, gp: GitProject, worktree: Path
    ) -> None:
        key = _session(worktree) / "run" / ("id_" + "rsa")
        key.parent.mkdir()
        key.write_text(self._SECRET)
        result = _dispose(gp, worktree)
        assert not result.refused
        assert not key.parent.exists()

    def test_one_holding_a_nested_repository_with_its_own_commit_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _session(worktree) / "server-run"
        (run / "credentials").mkdir(parents=True)
        (run / "credentials" / "token.txt").write_text(self._SECRET)
        repo = run / "data"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_file(repo, "notes.txt", "mine only\n")
        result = _dispose(gp, worktree)
        assert result.refused
        assert (repo / "notes.txt").exists()
        assert (run / "credentials" / "token.txt").exists()


class TestThePatchEquivalentBranch:
    """A branch landed by cherry-pick: disposal, a plain remove, then delete-branch."""

    def test_the_worktree_goes_by_a_plain_remove_and_the_branch_by_delete_branch(
        self, gp: GitProject, worktree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import argparse

        from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch

        monkeypatch.setattr("sys.stdin", io.StringIO())
        picked = commit_file(worktree, "feature.txt", "feature\n", "Feature")
        commit_file(gp.project, "other.txt", "other\n", "Other work on main")
        git(gp.project, "cherry-pick", picked)
        git(gp.project, "push", "-q", "origin", "main")
        git(gp.project, "fetch", "-q", "origin")
        assert git(gp.project, "rev-parse", "main") != git(worktree, "rev-parse", "HEAD")
        session = _session(worktree)
        (session / "notes").mkdir()
        (session / "notes" / "run.log").write_text("noise\n")

        result = _dispose(gp, worktree)
        assert not result.refused
        assert _plain_remove(gp, worktree) == 0

        args = argparse.Namespace(
            project_root=gp.project,
            branches=["topic"],
            protected_ref=None,
            dry_run=False,
            format="text",
        )
        assert cmd_delete_branch(args) == 0
        assert "topic" not in git(gp.project, "branch", "--list")
