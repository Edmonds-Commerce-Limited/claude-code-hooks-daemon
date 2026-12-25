"""A done worktree's loose files that lose nothing do not keep it (GitHub #1073, #644).

``worktree-reap --reap --whole`` keeps a worktree for any changed or untracked file. Three
kinds hold no work: a file whose exact content a live branch holds at the same path, the
``untracked/.gitignore`` the daemon writes itself, and a change inside what the daemon
generates. Everything else keeps the worktree, one byte is enough.

Real git and the real reap throughout.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_cleanup import blockers_line, worktree_blockers
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
)
from claude_code_hooks_daemon.utils.cli_command import whole_reap_command
from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_IGNORE_CONTENT
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    land_more,
    line_for,
    make_repo,
    run_reap,
    write,
)

_BLOCK = "<hooksdaemon>\n{}\n</hooksdaemon>\n"
_DOC = "# Hooks Daemon\n\n> Generated on 2026-12-0{} (v3.0.{}) by `generate-docs`.\n"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A project whose ``.gitignore`` does not name ``untracked/``."""
    root = make_repo(tmp_path)
    write(root / ".gitignore", ".claude/worktrees/\n")
    write(root / "CLAUDE.md", "Ours.\n\n" + _BLOCK.format("old"))
    write(root / ".claude" / "HOOKS-DAEMON.md", _DOC.format(1, 1))
    git(root, "add", ".gitignore", "CLAUDE.md", ".claude/HOOKS-DAEMON.md")
    git(root, "commit", "-m", "Project files")
    git(root, "push", "--quiet", "origin", "main")
    return root


@pytest.fixture
def worktree(repo: Path) -> Path:
    return add_done_worktree(repo)


def _reap(repo: Path, capsys: pytest.CaptureFixture[str]) -> str:
    run_reap(repo)
    return line_for(capsys.readouterr().out)


def _goes(repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = _reap(repo, capsys)
    assert line.startswith("REAPED"), line
    assert not worktree.exists()


def _stays(repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str], named: str) -> None:
    line = _reap(repo, capsys)
    assert line.startswith("KEEP"), line
    assert named in line
    assert worktree.is_dir()


def _live_branch(repo: Path, name: str, path: str, text: str) -> str:
    """A branch, unmerged and checked out nowhere, holding ``text`` at ``path``; its commit."""
    blob = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=text,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    tree = subprocess.run(
        ["git", "-C", str(repo), "mktree"],
        input=f"100644 blob {blob}\t{path}\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    sha = git(repo, "commit-tree", tree, "-p", "main", "-m", f"Work on {path}").strip()
    git(repo, "branch", name, sha)
    return sha


class TestTheDaemonsOwnIgnoreFile:
    def test_with_its_exact_text_it_holds_nothing(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)

        _goes(repo, worktree, capsys)

    def test_beside_a_session_directory(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)
        write(worktree / "untracked" / "scratch" / "ttl-24h" / "1-s" / ".scratch-session.json")

        _goes(repo, worktree, capsys)
        moved = repo / "untracked" / "scratch" / "ttl-24h"
        assert list(moved.glob("*/.scratch-session.json"))

    def test_an_ignored_file_beside_it_goes_with_the_worktree(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)
        write(worktree / "untracked" / "deep" / "cache.bin")

        _goes(repo, worktree, capsys)

    def test_with_one_changed_byte_it_keeps_the_worktree(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT + "#")

        _stays(repo, worktree, capsys, "untracked/")

    def test_a_second_file_beside_it_keeps_the_worktree(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "notes" / ".gitignore", SCRATCH_IGNORE_CONTENT)

        _stays(repo, worktree, capsys, "notes/")


class TestAFileALiveBranchHolds:
    def test_a_changed_file_equal_to_the_same_path_on_a_branch(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _live_branch(repo, "topic", "work.txt", "next\n")
        write(worktree / "work.txt", "next\n")

        _goes(repo, worktree, capsys)

    def test_an_older_commit_of_a_live_branch_counts(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        land_more(repo, worktree, "work.txt", "second\n")
        write(worktree / "work.txt", f"{NAME}\n")

        _goes(repo, worktree, capsys)

    def test_the_same_content_at_another_path_does_not_count(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _live_branch(repo, "topic", "other.txt", "next\n")
        write(worktree / "work.txt", "next\n")

        _stays(repo, worktree, capsys, "work.txt")

    def test_a_commit_no_ref_holds_does_not_count(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        sha = _live_branch(repo, "topic", "work.txt", "next\n")
        git(repo, "update-ref", "-d", "refs/heads/topic", sha)
        write(worktree / "work.txt", "next\n")

        _stays(repo, worktree, capsys, "work.txt")

    def test_an_untracked_file_a_live_branch_holds(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _live_branch(repo, "topic", "draft.md", "draft\n")
        write(worktree / "draft.md", "draft\n")

        _goes(repo, worktree, capsys)

    def test_one_unheld_file_beside_a_held_one_keeps_both(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _live_branch(repo, "topic", "draft.md", "draft\n")
        write(worktree / "draft.md", "draft\n")
        write(worktree / "zz.md", "mine alone\n")

        _stays(repo, worktree, capsys, "zz.md")
        assert (worktree / "draft.md").read_text(encoding="utf-8") == "draft\n"

    @pytest.mark.parametrize(
        "change",
        [
            lambda tree: git(tree, "add", "work.txt"),
            lambda tree: (tree / "work.txt").chmod(0o755),
        ],
        ids=["staged", "made executable"],
    )
    def test_a_change_the_content_does_not_tell_keeps_it(
        self,
        repo: Path,
        worktree: Path,
        capsys: pytest.CaptureFixture[str],
        change: Callable[[Path], object],
    ) -> None:
        _live_branch(repo, "topic", "work.txt", "next\n")
        write(worktree / "work.txt", "next\n")
        change(worktree)

        _stays(repo, worktree, capsys, "work.txt")

    def test_a_link_is_never_read_through(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _live_branch(repo, "topic", "draft.md", f"{NAME}\n")
        (worktree / "draft.md").symlink_to("work.txt")

        _stays(repo, worktree, capsys, "draft.md")


class TestWhatTheDaemonGenerates:
    def test_a_change_inside_the_marked_block(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "CLAUDE.md", "Ours.\n\n" + _BLOCK.format("new"))

        _goes(repo, worktree, capsys)

    def test_a_line_outside_the_block_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "CLAUDE.md", "Ours, edited.\n\n" + _BLOCK.format("new"))

        _stays(repo, worktree, capsys, "CLAUDE.md")

    def test_the_generated_handler_list(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / ".claude" / "HOOKS-DAEMON.md", _DOC.format(2, 2))

        _goes(repo, worktree, capsys)

    def test_a_handler_list_without_the_generators_header_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / ".claude" / "HOOKS-DAEMON.md", "My notes\n")

        _stays(repo, worktree, capsys, ".claude/HOOKS-DAEMON.md")


class TestThePlainRemovalNamesTheRoute:
    """The guard on a typed ``git worktree remove`` and the reap agree on these trees."""

    def test_the_guard_keeps_the_worktree_and_names_the_whole_reap(
        self, repo: Path, worktree: Path
    ) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": f"git worktree remove {worktree}"},
            "cwd": str(repo),
        }
        guard = DestructiveGitHandler()

        assert guard.matches(event)
        result = guard.handle(event)

        assert result.decision is Decision.DENY
        assert whole_reap_command(NAME) in (result.reason or "")
        assert "a live branch holds" in (result.reason or "")

    def test_the_keep_line_of_the_plain_reap_names_it_too(self, worktree: Path) -> None:
        write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)

        line = blockers_line(worktree, worktree_blockers(worktree, ()))

        assert whole_reap_command(NAME) in line
        assert "what the daemon generates" in line


class TestAWorktreeInsideAnother:
    def _inner(self, repo: Path, worktree: Path) -> Path:
        return add_done_worktree(
            repo, "agent-inner", path=worktree / ".claude" / "worktrees" / "agent-inner"
        )

    def test_unproven_work_in_the_inner_one_keeps_both_and_names_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        inner = self._inner(repo, worktree)
        write(inner / "draft.md")

        _stays(repo, worktree, capsys, str(inner))
        assert (inner / "draft.md").is_file()

    def test_a_done_inner_one_goes_first_and_then_the_outer(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        inner = self._inner(repo, worktree)

        run_reap(repo)

        out = capsys.readouterr().out
        assert not inner.exists(), out
        assert not worktree.exists(), out
