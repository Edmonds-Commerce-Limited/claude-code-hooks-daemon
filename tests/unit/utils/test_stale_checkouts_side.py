"""Stale-checkout detection reads the worktree side (Plan 00646, Task 1.4).

A record made on the other side of a shared checkout only LOOKS missing from
here. It is never stale and never offered a ``git worktree prune``.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_reaping import MINIMUM_AGE_SECONDS
from claude_code_hooks_daemon.core.worktree_side import (
    COULD_NOT_VERIFY_SIDE,
    JUDGE_FROM_OTHER_SIDE,
    ClassifiedWorktree,
    write_origin_marker,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord, run_git
from claude_code_hooks_daemon.utils.stale_checkouts import (
    StaleWorktree,
    _list_classified,
    collect_stale_report,
    find_other_side_worktrees,
    find_stale_worktrees,
    registered_checkouts,
)

FOREIGN_ROOT = "/nonexistent-root"
_OLD = float(MINIMUM_AGE_SECONDS) + 1.0


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "f.txt").write_text("x")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-m", "init")
    return root


def _foreign_worktree(repo: Path, name: str) -> Path:
    """A worktree whose links name the other side's root, so it looks missing here."""
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-b", name, str(wt))
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = f"{FOREIGN_ROOT}/wts/{name}"
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return wt


def _truly_gone_worktree(repo: Path, name: str) -> None:
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-b", name, str(wt))
    write_origin_marker(repo / ".git", name, repo)
    shutil.rmtree(wt)


def _find(repo: Path) -> tuple[StaleWorktree, ...]:
    return find_stale_worktrees(
        repo,
        "main",
        now=time.time(),
        age_fn=lambda _p: _OLD,
        process_cwds_fn=dict,
    )


class TestForeignSideIsNeverStale:
    def test_foreign_side_record_is_not_stale(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        assert _find(repo) == ()

    def test_unverifiable_record_is_not_stale(self, repo: Path) -> None:
        wt = repo / "wts" / "mystery"
        _git(repo, "worktree", "add", "-b", "mystery", str(wt))
        shutil.rmtree(wt)  # no origin marker: could be live on the other side
        assert _find(repo) == ()

    def test_truly_gone_alone_is_stale_with_prune(self, repo: Path) -> None:
        _truly_gone_worktree(repo, "gone")
        found = _find(repo)
        assert len(found) == 1
        assert found[0].commands == (
            "git worktree prune",
            daemon_cli_command_for_docs("delete-branch", "gone"),
        )

    def test_no_bare_prune_while_a_foreign_record_exists(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        _truly_gone_worktree(repo, "gone")
        found = _find(repo)
        assert len(found) == 1
        remove, delete = found[0].commands
        assert remove.startswith("git worktree remove ")
        assert remove.endswith("/wts/gone")
        assert delete == daemon_cli_command_for_docs("delete-branch", "gone")
        assert "would also drop" in " ".join(found[0].reasons)


class TestOtherSideListing:
    def test_find_other_side_lists_foreign_and_unverifiable(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        wt = repo / "wts" / "mystery"
        _git(repo, "worktree", "add", "-b", "mystery", str(wt))
        shutil.rmtree(wt)
        items = find_other_side_worktrees(_list_classified(repo, run_git))
        assert sorted(i.record.path.name for i in items) == ["far", "mystery"]

    def test_registered_checkouts_uses_the_local_path_of_a_foreign_record(self, repo: Path) -> None:
        wt = _foreign_worktree(repo, "far")
        assert wt.resolve() in registered_checkouts(repo)
        assert Path(FOREIGN_ROOT) / "wts" / "far" not in registered_checkouts(repo)


class TestReport:
    def test_report_labels_the_other_side_and_offers_no_prune(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        _truly_gone_worktree(repo, "gone")
        wt = repo / "wts" / "mystery"
        _git(repo, "worktree", "add", "-b", "mystery", str(wt))
        shutil.rmtree(wt)
        report = collect_stale_report(repo, "main", processes_fn=tuple)
        assert report is not None
        assert JUDGE_FROM_OTHER_SIDE in report
        assert COULD_NOT_VERIFY_SIDE in report
        assert "git worktree prune\n" not in report + "\n"

    def test_unverifiable_alone_is_listed_with_its_per_path_route(self, repo: Path) -> None:
        wt = repo / "wts" / "mystery"
        _git(repo, "worktree", "add", "-b", "mystery", str(wt))
        shutil.rmtree(wt)
        report = collect_stale_report(repo, "main", processes_fn=tuple)
        assert report is not None
        assert COULD_NOT_VERIFY_SIDE in report
        assert "if this side made it: git worktree remove " in report
        assert str(wt) in report

    def test_unreadable_worktree_file_is_reported_not_silent(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import claude_code_hooks_daemon.utils.stale_checkouts as module

        def boom(*_args: object) -> tuple[ClassifiedWorktree, ...]:
            raise PermissionError("unreadable gitdir")

        monkeypatch.setattr(module, "classify_listing", boom)
        _foreign_worktree(repo, "far")
        assert _list_classified(repo, run_git) == ()
        report = collect_stale_report(repo, "main", processes_fn=tuple)
        assert report is not None
        assert "WORKTREES NOT READ" in report

    def test_other_side_alone_keeps_the_report_quiet(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        assert collect_stale_report(repo, "main", processes_fn=tuple) is None

    def test_classifies_once_per_scan(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _foreign_worktree(repo, "far")
        _truly_gone_worktree(repo, "gone")
        import claude_code_hooks_daemon.utils.stale_checkouts as module
        from claude_code_hooks_daemon.core import worktree_side

        calls: list[int] = []
        real = worktree_side.classify_listing

        def counting(
            records: tuple[WorktreeRecord, ...], common: Path
        ) -> tuple[ClassifiedWorktree, ...]:
            calls.append(1)
            return real(records, common)

        monkeypatch.setattr(module, "classify_listing", counting)
        collect_stale_report(repo, "main", processes_fn=tuple)
        assert len(calls) == 1
