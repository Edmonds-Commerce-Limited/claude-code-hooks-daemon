"""``worktree-reap --reap --whole``: the reviewer's third round (Plan 00665 Task 3.2a).

- E1: the process table is read once for the judging of every worktree, and again only at each
  reaped worktree's re-read, which must see a process that arrived in the window;
- E2: the prompt-time reapable count never walks the open-file table, since it only names the
  verb and the explicit run judges everything again;
- a commit only the worktree's reflog and a remote-tracking ref hold is pinned, because the
  forge can delete that remote branch and the reap removes the reflog.

Real repositories throughout; the process table is injected at its seam.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from tests.support.done_worktree import (
    LATER,
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    real_device,
    reap_args,
    run_reap,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import whole_worktree_reap
from claude_code_hooks_daemon.core.whole_worktree_reap import (
    OpenFiles,
    WholeReapSeams,
    collect_open_files,
    count_reapable,
)
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_SECOND = "agent-bbbbbbbb"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


class TestTheProcessTableIsReadOncePerJudging:
    def test_two_reaped_worktrees_read_the_open_files_once_to_judge_and_once_each_to_reread(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo)
        add_done_worktree(repo, _SECOND, tracked="second.txt")
        reads: list[int] = []

        def open_files() -> OpenFiles:
            reads.append(1)
            return OpenFiles()

        rc = cmd_worktree_reap(
            reap_args(project_root=str(repo)),
            run_fn=None,
            open_files_fn=open_files,
            age_fn=lambda _p: 999_999.0,
            process_cwds_fn=lambda: {1: Path("/x")},
            now_fn=lambda: time.time() + LATER,
            device_of_fn=real_device,
            own_worktree_fn=lambda: None,
            before_reread_fn=None,
        )

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert line_for(out, _SECOND).startswith("REAPED"), out
        assert len(reads) == 3, out


class TestTheCountNeverWalksTheOpenFileTable:
    def test_count_reapable_judges_with_an_open_file_seam_that_reads_nothing(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        add_done_worktree(repo)
        seen: list[WholeReapSeams] = []
        original = whole_worktree_reap.WholeReap.__init__

        def capture(self: Any, repo_root: Path, seams: WholeReapSeams, **kwargs: Any) -> None:
            seen.append(seams)
            original(self, repo_root, seams, **kwargs)

        monkeypatch.setattr(whole_worktree_reap.WholeReap, "__init__", capture)

        count_reapable(repo, BranchesConfig(), now_fn=lambda: time.time() + LATER)

        assert seen, "count_reapable judged nothing"
        assert seen[0].open_files_fn is not collect_open_files
        assert seen[0].open_files_fn() == OpenFiles()


class TestANestedRepositoryInIgnoredOutputKeepsIt:
    """The O10 gate's reason: an ignored cache can hold a repository with unpushed commits.

    The whole reap removes ignored output by design, so it does not call that gate; its one
    walk of the whole tree, ignored directories included, refuses any nested ``.git``.
    """

    def test_a_git_dir_inside_an_ignored_cache_keeps_the_worktree_and_is_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        nested = path / ".ansible" / "collections" / "pkg"
        (nested / ".git").mkdir(parents=True)
        (nested / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert line_for(out).startswith("KEEP"), out
        assert "nested repository" in line_for(out)
        assert (nested / ".git" / "HEAD").is_file()

    def test_a_git_file_inside_an_ignored_cache_keeps_the_worktree_and_is_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        nested = path / ".ansible" / "collections" / "linked"
        nested.mkdir(parents=True)
        (nested / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert line_for(out).startswith("KEEP"), out
        assert "nested repository" in line_for(out)
        assert (nested / ".git").is_file()

    def test_a_bare_repository_inside_an_ignored_cache_keeps_the_worktree_and_is_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        bare = path / ".ansible" / "mirror.git"
        (bare / "objects").mkdir(parents=True)
        (bare / "refs").mkdir()
        (bare / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert line_for(out).startswith("KEEP"), out
        assert "nested repository" in line_for(out)
        assert ".ansible/mirror.git" in line_for(out)
        assert (bare / "HEAD").is_file()

    def test_an_ignored_symlink_is_never_descended_and_its_target_survives(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        outside = tmp_path / "outside"
        (outside / ".git").mkdir(parents=True)
        (outside / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (path / ".ansible").mkdir()
        (path / ".ansible" / "link").symlink_to(outside)

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
        assert (outside / ".git" / "HEAD").is_file()


class TestPinExpiryDeletesOnlyPins:
    def test_a_ledger_entry_naming_a_branch_is_never_deleted_and_is_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "branch", "keep-me")
        ledger = repo / ".git" / whole_worktree_reap.PINS_LEDGER_NAME
        ledger.write_text(json.dumps({"refs/heads/keep-me": 0.0}), encoding="utf-8")

        run_reap(repo)

        out = capsys.readouterr().out
        assert "keep-me" in git(repo, "branch", "--list", "keep-me"), out
        assert "refs/heads/keep-me" in out
        assert "not a pin" in out


class TestARemoteOnlyCommitIsPinned:
    def test_a_reflog_commit_only_a_remote_tracking_ref_reaches_is_pinned(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        git(path, "checkout", "--quiet", "--detach")
        (path / "x.txt").write_text("on another remote branch only\n", encoding="utf-8")
        git(path, "add", "x.txt")
        git(path, "commit", "-m", "Remote only")
        remote_only = git(path, "rev-parse", "HEAD").strip()
        git(path, "push", "--quiet", "origin", "HEAD:refs/heads/elsewhere")
        git(repo, "fetch", "--quiet", "origin")
        git(path, "checkout", "--quiet", NAME)

        run_reap(repo)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        pins = git(repo, "for-each-ref", "--format=%(objectname)", f"refs/reaped/{NAME}/")
        assert remote_only in pins.split(), out
