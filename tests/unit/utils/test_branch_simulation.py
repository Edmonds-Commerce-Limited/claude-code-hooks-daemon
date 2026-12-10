"""Tests for branch_simulation: the branch each git run of a command runs on (issue #629, C1).

A guard reading git state before the command runs sees the branch checked out
NOW. ``git checkout main && git merge --ff-only topic`` runs the merge on
``main`` although ``topic`` is checked out when the hook fires, so every
switch earlier in the same command has to be simulated.

Every test builds a real repository under ``tmp_path``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.branch_simulation import (
    RunSite,
    rebase_branch,
    run_sites,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import git_invocations
from tests.support.git_fixtures import commit_content, run_git

_DEFAULT = "main"


def _identity(repo: Path) -> None:
    run_git(repo, "config", "user.email", "t@t")
    run_git(repo, "config", "user.name", "tester")
    run_git(repo, "config", "commit.gpgsign", "false")


def _repo(path: Path) -> Path:
    path.mkdir()
    run_git(path, "init", "-b", _DEFAULT)
    _identity(path)
    commit_content(path, "root")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with ``main`` and a ``topic`` one commit ahead; ``topic`` checked out."""
    work = _repo(tmp_path / "work")
    run_git(work, "checkout", "-b", "topic")
    commit_content(work, "topic work")
    return work


def _site(command: str, cwd: Path, subcommand: str) -> RunSite:
    found = [site for site in run_sites(command, cwd) if site.run.subcommand == subcommand]
    assert len(found) == 1, found
    return found[0]


class TestRunSites:
    def test_without_a_switch_the_current_branch_is_used(self, repo: Path) -> None:
        assert _site("git merge main", repo, "merge").branches == frozenset({"topic"})

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout main && git merge --ff-only topic",
            "git switch main && git merge --ff-only topic",
            "git checkout -q main && git merge --ff-only topic",
            "git checkout main -- && git merge --ff-only topic",
        ],
    )
    def test_a_certain_switch_names_the_branch_for_later_runs(
        self, repo: Path, command: str
    ) -> None:
        assert _site(command, repo, "merge").branches == frozenset({_DEFAULT})

    @pytest.mark.parametrize(
        ("command", "branch"),
        [
            ("git checkout -b fresh && git merge main", "fresh"),
            ("git checkout -B main && git merge topic", _DEFAULT),
            ("git switch -c fresh && git merge main", "fresh"),
            ("git switch --create fresh && git merge main", "fresh"),
            ("git switch -C main && git merge topic", _DEFAULT),
            ("git checkout --orphan fresh && git merge main", "fresh"),
        ],
    )
    def test_creating_switches_name_the_new_branch(
        self, repo: Path, command: str, branch: str
    ) -> None:
        assert _site(command, repo, "merge").branches == frozenset({branch})

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout main; git merge topic",
            "git checkout main || git merge topic",
            "git checkout main | cat && git merge topic",
            "true || git checkout main && git merge topic",
        ],
    )
    def test_an_uncertain_switch_keeps_both_branches(self, repo: Path, command: str) -> None:
        assert _site(command, repo, "merge").branches == frozenset({"topic", _DEFAULT})

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout -- content-0.txt && git merge main",
            "git checkout main -- content-0.txt && git merge main",
            "git checkout content-0.txt && git merge main",
            "git checkout -p main && git merge main",
            "git checkout no-such-thing && git merge main",
        ],
    )
    def test_path_checkouts_do_not_switch(self, repo: Path, command: str) -> None:
        assert _site(command, repo, "merge").branches == frozenset({"topic"})

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout HEAD~1 && git merge main",
            "git checkout --detach main && git merge main",
            "git switch --detach main && git merge main",
        ],
    )
    def test_a_commit_checkout_detaches(self, repo: Path, command: str) -> None:
        assert _site(command, repo, "merge").branches == frozenset({None})

    def test_dash_returns_to_the_previous_branch(self, repo: Path) -> None:
        run_git(repo, "checkout", _DEFAULT)
        assert _site("git checkout - && git merge x", repo, "merge").branches == frozenset(
            {"topic"}
        )

    def test_dash_after_a_simulated_switch(self, repo: Path) -> None:
        command = "git checkout main && git checkout - && git merge x"
        assert _site(command, repo, "merge").branches == frozenset({"topic"})

    def test_a_branch_created_earlier_in_the_command_is_a_branch(self, repo: Path) -> None:
        command = "git branch fresh && git checkout main && git checkout fresh && git merge x"
        assert _site(command, repo, "merge").branches == frozenset({"fresh"})

    def test_a_remote_only_branch_is_checked_out_by_guess(self, tmp_path: Path) -> None:
        seed = _repo(tmp_path / "seed")
        run_git(seed, "branch", "feature")
        work = tmp_path / "clone"
        run_git(tmp_path, "clone", str(seed), str(work))
        _identity(work)
        assert _site("git checkout feature && git merge x", work, "merge").branches == frozenset(
            {"feature"}
        )

    def test_a_switch_in_another_repository_does_not_move_this_one(
        self, repo: Path, tmp_path: Path
    ) -> None:
        other = _repo(tmp_path / "other")
        run_git(other, "checkout", "-b", "elsewhere")
        command = f"git -C {other} checkout main && git merge --ff-only x"
        assert _site(command, repo, "merge").branches == frozenset({"topic"})

    def test_a_switch_through_dash_c_moves_that_repository(
        self, repo: Path, tmp_path: Path
    ) -> None:
        other = _repo(tmp_path / "other")
        run_git(other, "checkout", "-b", "elsewhere")
        command = f"git -C {other} checkout main && git -C {other} merge --ff-only x"
        assert _site(command, repo, "merge").branches == frozenset({_DEFAULT})

    def test_a_switch_after_the_run_does_not_count(self, repo: Path) -> None:
        command = "git merge main && git checkout main"
        assert _site(command, repo, "merge").branches == frozenset({"topic"})

    def test_a_rebase_with_a_branch_argument_ends_on_that_branch(self, repo: Path) -> None:
        run_git(repo, "checkout", _DEFAULT)
        command = "git rebase main topic && git merge x"
        assert _site(command, repo, "merge").branches == frozenset({"topic"})

    def test_a_site_carries_the_directory_it_runs_in(self, repo: Path) -> None:
        assert _site("git merge main", repo, "merge").directory == repo


class TestRunSitesJudgedSubcommands:
    """Plan 00655: with none of the caller's judged subcommands present, no git runs."""

    def test_no_judged_run_reads_no_repository_state(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError(f"spawned a process: {args}")

        monkeypatch.setattr(subprocess, "Popen", refuse)
        assert run_sites("git checkout main && git status", repo, frozenset({"push"})) == []

    def test_a_judged_run_keeps_every_site_for_the_simulation(self, repo: Path) -> None:
        sites = run_sites("git checkout main && git push", repo, frozenset({"push"}))
        assert [site.run.subcommand for site in sites] == ["checkout", "push"]
        assert sites[1].branches == frozenset({_DEFAULT})


class TestRebaseBranch:
    @pytest.mark.parametrize(
        ("command", "branch"),
        [
            ("git rebase main topic", "topic"),
            ("git rebase --onto main old topic", "topic"),
            ("git rebase -X theirs main topic", "topic"),
            ("git rebase --root topic", "topic"),
            ("git rebase -i main topic", "topic"),
            ("git rebase main", None),
            ("git rebase --onto main old", None),
            ("git rebase --continue", None),
        ],
    )
    def test_the_branch_argument(self, command: str, branch: str | None) -> None:
        (run,) = git_invocations(command)
        assert rebase_branch(run) == branch
