"""Tests for commit_runs_in_foreign_repo (ledger 00474 N300/N305)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.commit_location import (
    CommitLocation,
    alternate_git_location,
    commit_runs_in_foreign_repo,
    read_commit_location,
    scan_environment,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import CommitReading, read_commit_form


def _init(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path.resolve()


def _reading(command: str) -> CommitReading:
    return read_commit_form(command)


class TestAlternateGitLocation:
    """The tokens that move what a commit records are named; others are not."""

    @pytest.mark.parametrize(
        ("command", "named"),
        [
            ("GIT_INDEX_FILE=x git commit", "GIT_INDEX_FILE"),
            ("git --git-dir=x commit", "--git-dir"),
            ("git --work-tree x commit", "--work-tree"),
            ("git -c core.worktree=x commit", "core.worktree"),
            ("git --config-env=core.worktree=V commit", "--config-env"),
            ("git --config-env core.worktree=V commit", "--config-env"),
            ("GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.worktree git commit", "GIT_CONFIG_KEY_0"),
            ("GIT_CONFIG_PARAMETERS=\"'core.worktree=x'\" git commit", "GIT_CONFIG_PARAMETERS"),
        ],
    )
    def test_a_location_token_is_named(self, command: str, named: str) -> None:
        assert alternate_git_location(command) == named

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x",
            "git -c user.name=x commit",
            "git --config-env=user.name=V commit",
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.name git commit",
        ],
    )
    def test_an_unrelated_token_is_not(self, command: str) -> None:
        assert alternate_git_location(command) is None


class TestReadCommitLocation:
    """A literal location is read as git would resolve it; anything else is left alone."""

    @staticmethod
    def _read(command: str, cwd: Path | None) -> CommitLocation:
        return read_commit_location(command, _reading(command), cwd)

    def test_an_absolute_value_is_kept(self, tmp_path: Path) -> None:
        location = self._read("GIT_INDEX_FILE=/x/index git commit -m x", tmp_path)

        assert location.env == {"GIT_INDEX_FILE": "/x/index"}

    def test_a_relative_value_is_resolved_from_the_commit_directory(self, tmp_path: Path) -> None:
        location = self._read("GIT_DIR=.git git commit -m x", tmp_path)

        assert location.env == {"GIT_DIR": str(tmp_path.resolve() / ".git")}
        assert location.work_tree == tmp_path.resolve()

    def test_a_relative_value_after_a_dash_c_move_is_resolved_from_there(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "sub").mkdir()

        location = self._read("git -C sub --work-tree=. commit -m x", tmp_path)

        assert location.env == {"GIT_WORK_TREE": str(tmp_path.resolve() / "sub")}

    def test_an_option_outranks_the_variable_and_the_config(self, tmp_path: Path) -> None:
        command = "GIT_WORK_TREE=/env git -c core.worktree=/cfg --work-tree=/opt commit -m x"

        assert self._read(command, tmp_path).env == {"GIT_WORK_TREE": "/opt"}

    def test_the_config_alone_sets_the_work_tree(self, tmp_path: Path) -> None:
        location = self._read("git -c core.worktree=/cfg commit -m x", tmp_path)

        assert location.env == {"GIT_WORK_TREE": "/cfg"}
        assert location.work_tree == Path("/cfg")

    @pytest.mark.parametrize(
        "command",
        [
            "GIT_INDEX_FILE=$X git commit -m x",
            "GIT_INDEX_FILE=`pwd`/i git commit -m x",
            "GIT_DIR=$(pwd)/.git git commit -m x",
            "GIT_DIR=.g* git commit -m x",
            "GIT_DIR=~/r/.git git commit -m x",
            "GIT_DIR=/ok GIT_INDEX_FILE=$X git commit -m x",
            "git add a && GIT_INDEX_FILE=/x/i git commit -m x",
            "GIT_INDEX_FILE=/x/i git commit -m x; git commit -m y",
            "cd $X && GIT_DIR=.git git commit -m x",
        ],
    )
    def test_a_value_that_cannot_be_read_gives_no_location(
        self, command: str, tmp_path: Path
    ) -> None:
        assert self._read(command, tmp_path) == CommitLocation()

    def test_a_relative_value_with_no_directory_gives_no_location(self) -> None:
        assert self._read("GIT_DIR=.git git commit -m x", None) == CommitLocation()

    def test_no_location_token_gives_no_location(self, tmp_path: Path) -> None:
        assert self._read("git commit -m x", tmp_path) == CommitLocation()


class TestScanEnvironment:
    def test_nothing_named_and_nothing_simulated_is_the_default_environment(self) -> None:
        assert scan_environment(CommitLocation(), None) is None

    def test_the_location_is_the_environment(self) -> None:
        location = CommitLocation(env={"GIT_DIR": "/x"})

        assert scan_environment(location, None) == {"GIT_DIR": "/x"}

    def test_a_simulated_index_wins_over_the_location(self) -> None:
        location = CommitLocation(env={"GIT_INDEX_FILE": "/a"})

        assert scan_environment(location, {"GIT_INDEX_FILE": "/b"}) == {"GIT_INDEX_FILE": "/b"}


class TestCommitRunsInForeignRepo:
    """The gate stands down only when the commit certainly runs elsewhere."""

    @pytest.fixture
    def project(self, tmp_path: Path) -> Path:
        """The project's own repository."""
        return _init(tmp_path / "project")

    def test_no_cwd_is_not_foreign(self, project: Path) -> None:
        """Without a cwd the commit is judged against this project."""
        assert commit_runs_in_foreign_repo(_reading("git commit -m x"), None, project) is False

    def test_cwd_inside_project_is_not_foreign(self, project: Path) -> None:
        """A commit run from the project's own root is not foreign."""
        assert commit_runs_in_foreign_repo(_reading("git commit -m x"), project, project) is False

    def test_cwd_outside_any_repo_is_not_foreign(self, project: Path, tmp_path: Path) -> None:
        """A directory in no repository cannot be called another repository."""
        bare = tmp_path / "plain"
        bare.mkdir()
        assert commit_runs_in_foreign_repo(_reading("git commit -m x"), bare, project) is False

    def test_cwd_in_other_repo_is_foreign(self, project: Path, tmp_path: Path) -> None:
        """A commit run inside another checkout is foreign."""
        other = _init(tmp_path / "other")
        assert commit_runs_in_foreign_repo(_reading("git commit -m x"), other, project) is True

    def test_dash_c_into_other_repo_is_foreign(self, project: Path, tmp_path: Path) -> None:
        """A -C move into another checkout makes the commit foreign."""
        other = _init(tmp_path / "other")
        reading = _reading(f"git -C {other} commit -m x")
        assert commit_runs_in_foreign_repo(reading, project, project) is True
