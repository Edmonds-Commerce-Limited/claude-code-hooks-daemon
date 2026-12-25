"""``worktree-reap`` accounts for every worktree git lists, and a named base adds a proof.

GitHub #1099: worktrees outside the covered folders were left out without a line, and a run that
was cut short looked like a complete one. GitHub #1106: with ``--base-branch <line>`` the default
branch stopped counting as a proof, so work it already held was kept.
"""

import argparse
import subprocess
from pathlib import Path

import pytest
from tests.unit.daemon.test_cli_worktree_reap_declared_line import (
    _LINE,
    _NAME,
    _git,
    _identity,
    repo,
)

from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

__all__ = ["_identity", "repo"]

pytestmark = pytest.mark.usefixtures("default_branch_is_main")


def _reap(root: Path, *, act: bool = False, only: list[str] | None = None, base: str = "") -> int:
    args = argparse.Namespace(
        project_root=str(root),
        base_branch=base or None,
        reap=act,
        only=only,
        reap_branches=False,
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


@pytest.fixture
def outside(repo: Path) -> Path:
    """A registered worktree in a folder the reap does not cover."""
    path = repo / "drafts" / "one"
    _git(repo, "worktree", "add", "-q", "--detach", str(path), "main")
    return path


class TestEveryListedWorktreeIsAccountedFor:
    @pytest.mark.parametrize("act", [False, True])
    def test_one_outside_the_folders_is_named_and_counted(
        self, repo: Path, outside: Path, act: bool, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(repo, act=act)
        lines = capsys.readouterr().out.splitlines()
        named = [line for line in lines if line.startswith("SKIPPED") and str(outside) in line]
        assert len(named) == 1
        assert ".claude/worktrees/" in named[0]
        assert lines[-1] == "judged 1 of 2 listed; 1 skipped"
        assert outside.is_dir()

    def test_the_first_line_says_how_many_there_are(
        self, repo: Path, outside: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(repo)
        first = capsys.readouterr().out.splitlines()[0]
        assert first.startswith("2 linked worktrees listed")
        assert "judged" in first

    def test_none_to_judge_still_names_the_other(
        self, repo: Path, outside: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _git(repo, "worktree", "remove", str(repo / ".claude" / "worktrees" / _NAME))
        _git(repo, "branch", "-D", _NAME)
        _reap(repo)
        lines = capsys.readouterr().out.splitlines()
        assert any(str(outside) in line for line in lines)
        assert lines[-1] == "judged 0 of 1 listed; 1 skipped"

    def test_a_named_one_is_judged_alone(
        self, repo: Path, outside: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(repo, only=[_NAME])
        out = capsys.readouterr().out
        assert str(outside) not in out
        assert "listed" not in out


class TestANamedBaseAddsAProof:
    @pytest.fixture
    def landed(self, repo: Path) -> Path:
        """A worktree whose work is merged into the default and not into the line."""
        tree = repo / ".claude" / "worktrees" / "agent-main-1"
        _git(repo, "worktree", "add", "-q", "-b", "agent-main-1", str(tree), "main")
        (tree / "other.txt").write_text("other\n")
        _git(tree, "add", "other.txt")
        _git(tree, "commit", "-q", "-m", "other")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge the other", "agent-main-1")
        _git(repo, "push", "-q", "origin", "main")
        return tree

    def test_what_the_default_holds_is_removed_with_the_line_named(
        self, repo: Path, landed: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(repo, act=True, only=["agent-main-1"], base=_LINE)
        assert "REAPED" in capsys.readouterr().out
        assert not landed.exists()

    def test_what_neither_holds_is_kept(
        self, repo: Path, landed: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (landed / "more.txt").write_text("more\n")
        _git(landed, "add", "more.txt")
        _git(landed, "commit", "-q", "-m", "more")
        _reap(repo, act=True, only=["agent-main-1"], base=_LINE)
        assert "KEEP" in capsys.readouterr().out
        assert landed.is_dir()
        assert (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "show-ref",
                    "--verify",
                    "--quiet",
                    "refs/heads/agent-main-1",
                ],
                check=False,
            ).returncode
            == 0
        )
