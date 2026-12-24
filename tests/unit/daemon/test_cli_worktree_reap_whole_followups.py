"""``worktree-reap --reap --whole`` follow-ups agreed with the reviewer (Plan 00665 Task 3.2a).

- an open file inside a worktree holds it even when the process's cwd is outside;
- the merged proof names the one ref it read and that ref's SHA, read once;
- a submodule refusal names the submodule and says no per-commit check is built;
- the help says how long the pins live.

Real repositories throughout; the process table is injected at its seam.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
)

from claude_code_hooks_daemon.core.whole_worktree_reap import OpenFiles
from claude_code_hooks_daemon.utils.git_repo import GitResult, run_git

pytestmark = pytest.mark.usefixtures("default_branch_is_main")


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


class TestAnOpenFileHoldsTheWorktree:
    def test_a_process_with_its_cwd_outside_and_a_file_open_inside_refuses_and_is_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        held = OpenFiles(paths={4242: (path / "work.txt",)}, names={4242: "tail"})

        rc = run_reap(repo, process_cwds={4242: Path("/x")}, open_files=held)

        out = capsys.readouterr().out
        assert rc == 1, out
        line = line_for(out)
        assert line.startswith("KEEP"), out
        assert "4242" in line
        assert "(tail)" in line
        assert path.is_dir()

    def test_a_symlinked_worktree_path_gives_the_same_answer(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        link = tmp_path / "link"
        link.symlink_to(path)
        held = OpenFiles(paths={77: (link / "work.txt",)}, names={77: "less"})

        run_reap(repo, open_files=held)

        out = capsys.readouterr().out
        assert line_for(out).startswith("KEEP"), out
        assert "77" in line_for(out)
        assert path.is_dir()

    def test_a_file_open_outside_the_worktree_does_not_hold_it(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        held = OpenFiles(paths={5: (tmp_path / "elsewhere.txt",)}, names={5: "cat"})

        run_reap(repo, open_files=held)

        assert line_for(capsys.readouterr().out).startswith("REAPED")
        assert not path.exists()

    def test_an_unreadable_fd_table_is_counted_in_the_verdict_never_refused_on_its_own(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)

        rc = run_reap(repo, open_files=OpenFiles(unreadable=3))

        out = capsys.readouterr().out
        assert rc == 0, out
        line = line_for(out)
        assert line.startswith("REAPED"), out
        assert "3 process fd tables could not be read" in line
        assert not path.exists()


class TestTheProofNamesOneRef:
    def test_the_reaped_line_names_the_ref_and_its_sha(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo)
        sha = git(repo, "rev-parse", "origin/main").strip()

        run_reap(repo)

        line = line_for(capsys.readouterr().out)
        assert line.startswith("REAPED"), line
        assert f"origin/main {sha}" in line

    def test_a_ref_moved_after_the_proof_does_not_change_the_named_sha(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo)
        sha = git(repo, "rev-parse", "origin/main").strip()
        first = git(repo, "rev-list", "--max-parents=0", "main").strip()

        def move_the_ref(_path: Path) -> None:
            git(repo, "update-ref", "refs/remotes/origin/main", first)

        run_reap(repo, before_reread=move_the_ref)

        line = line_for(capsys.readouterr().out)
        assert f"origin/main {sha}" in line
        assert first not in line

    def test_the_fetch_happens_once_before_every_proof(self, repo: Path) -> None:
        add_done_worktree(repo)
        verbs: list[str] = []

        def counting(cwd: Path, *args: str, timeout: float | None = None) -> GitResult:
            verbs.append(args[0])
            if timeout is None:
                return run_git(cwd, *args)
            return run_git(cwd, *args, timeout=timeout)

        run_reap(repo, run_fn=counting)

        assert verbs.count("fetch") == 1
        assert verbs.index("fetch") < verbs.index("merge-base")


class TestASubmoduleIsNamed:
    def test_the_refusal_names_the_submodule_and_says_no_per_commit_check_is_built(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        tip = git(path, "rev-parse", "HEAD").strip()
        git(path, "update-index", "--add", "--cacheinfo", f"160000,{tip},libs/x")
        gitdir = Path(git(path, "rev-parse", "--absolute-git-dir").strip())
        (gitdir / "modules" / "libs-x").mkdir(parents=True)
        (gitdir / "modules" / "libs-x" / "HEAD").write_text("ref: refs/heads/m\n", encoding="utf-8")

        run_reap(repo)

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert (
            "submodule libs/x has its own git dir; a per-commit check for submodules is not "
            "built, so it is kept"
        ) in line
        assert path.is_dir()


class TestTheHelpStatesThePinLifetime:
    def test_the_whole_flag_says_pins_expire_14_days_after_the_reap(self) -> None:
        from claude_code_hooks_daemon.daemon.cli import build_parser

        parser = build_parser()
        subparsers = next(
            action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
        )
        text = " ".join(subparsers.choices["worktree-reap"].format_help().split())
        assert "refs/reaped/" in text
        assert "14 days after the reap" in text
        assert "cleared only at the start of a --whole run" in text
