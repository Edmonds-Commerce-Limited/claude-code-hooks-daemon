"""Three small faults of the branch hygiene commands.

GitHub #1083: a declared line with only a remote-tracking ref was refused as a base by its plain
name. GitHub #1093: "would delete <name>" did not say that a branch is meant, beside a worktree of
the same name. GitHub #1110: a branch's config section stayed when git config was locked for a
moment, and nothing named the way to remove it.
"""

import argparse
import logging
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

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_exec
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep, validated_proof_target
from claude_code_hooks_daemon.core.branch_delete_exec import delete_local_branch
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

__all__ = ["_identity", "repo"]

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_DECLARED = BranchesConfig(integration_lines=["release/*"])


@pytest.fixture
def remote_only(repo: Path) -> Path:
    """The repository whose declared line exists only as a remote-tracking ref."""
    _git(repo, "checkout", "-q", "main")
    _git(repo, "branch", "-q", "-D", _LINE)
    return repo


class TestALineThatOnlyTheRemoteHas:
    @pytest.mark.parametrize("requested", [_LINE, f"origin/{_LINE}"])
    def test_both_names_are_the_same_target(self, remote_only: Path, requested: str) -> None:
        found = validated_proof_target(remote_only, _DECLARED, "main", requested)
        assert found == f"refs/remotes/origin/{_LINE}"

    def test_an_undeclared_one_is_still_refused(self, remote_only: Path) -> None:
        _git(remote_only, "push", "-q", "origin", "main:refs/heads/other")
        assert validated_proof_target(remote_only, _DECLARED, "main", "other") is None

    @pytest.mark.parametrize("whole", [False, True])
    @pytest.mark.parametrize("requested", [_LINE, f"origin/{_LINE}"])
    def test_the_reap_proves_against_it(
        self,
        remote_only: Path,
        requested: str,
        whole: bool,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        args = argparse.Namespace(
            project_root=str(remote_only),
            base_branch=requested,
            reap=True,
            whole=whole,
            only=[_NAME],
            reap_branches=False,
        )
        cmd_worktree_reap(
            args,
            age_fn=lambda _p: 999_999.0,
            now_fn=lambda: 4_000_000_000.0,
            process_cwds_fn=lambda: {1: Path("/elsewhere")},
        )
        captured = capsys.readouterr()
        assert "REAPED" in captured.out, captured.out + captured.err
        assert not (remote_only / ".claude" / "worktrees" / _NAME).exists()


def test_the_dry_run_says_that_it_means_the_branch(repo: Path) -> None:
    tree = repo / "agent-demo"
    _git(repo, "checkout", "-q", "main")
    _git(repo, "worktree", "add", "-q", "-b", "agent-demo", str(tree))
    (tree / "work.txt").write_text("demo\n")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "demo")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge demo", "agent-demo")
    _git(repo, "push", "-q", "origin", "main")
    _git(tree, "switch", "-q", "-c", "fix/demo")
    report = clean_sweep(repo, BranchesConfig(), dry_run=True)
    (line,) = [each for each in report.commands if "agent-demo" in each]
    assert line.startswith("would delete the branch agent-demo (proven merged into ")
    assert f"the worktree {tree} is on fix/demo and is not touched" in line


class TestALockedConfig:
    @pytest.fixture
    def merged(self, repo: Path) -> str:
        _git(repo, "branch", "-q", "done", "main")
        _git(repo, "config", "branch.done.remote", "origin")
        return _git(repo, "rev-parse", "done")

    def _section(self, root: Path) -> str:
        return subprocess.run(
            ["git", "-C", str(root), "config", "--get", "branch.done.remote"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()

    def test_a_lock_held_for_a_moment_is_waited_for(
        self, repo: Path, merged: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = repo / ".git" / "config.lock"
        lock.touch()
        waits: list[float] = []

        def released(seconds: float) -> None:
            waits.append(seconds)
            lock.unlink()

        monkeypatch.setattr(branch_delete_exec, "_sleep", released)
        assert delete_local_branch(repo, "done", merged) is None
        assert self._section(repo) == ""
        assert len(waits) == 1

    def test_a_lock_that_stays_names_the_cleanup(
        self,
        repo: Path,
        merged: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        (repo / ".git" / "config.lock").touch()
        waits: list[float] = []
        monkeypatch.setattr(branch_delete_exec, "_sleep", waits.append)
        with caplog.at_level(logging.WARNING):
            assert delete_local_branch(repo, "done", merged) is None
        assert 0 < sum(waits) < 5
        assert "git config --remove-section branch.done" in caplog.text
        assert self._section(repo) == "origin"
