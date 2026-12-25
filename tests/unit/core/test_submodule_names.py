"""A name that lives in a submodule is answered as one (GitHub #644).

The branch tools read the superproject only. Asked for a branch or a worktree of a submodule
they said that it does not exist, which reads like a typo. They now name the submodule and
what covers it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_removal_request import RemovalNotFiled, file_removal
from claude_code_hooks_daemon.core.submodule_names import (
    submodule_with_branch,
    submodule_with_worktree,
)
from claude_code_hooks_daemon.daemon import branch_safety
from tests.support.done_worktree import git, git_environment, make_repo, run_reap


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def wrapper(tmp_path: Path) -> Path:
    """A project with the submodule ``libs/fork``, which has the branch ``topic``."""
    (tmp_path / "up").mkdir()
    upstream = make_repo(tmp_path / "up")
    repo = make_repo(tmp_path)
    git(
        repo,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "--quiet",
        str(upstream),
        "libs/fork",
    )
    git(repo, "commit", "-m", "Add the fork")
    git(repo, "push", "--quiet", "origin", "main")
    git(repo / "libs" / "fork", "branch", "topic")
    return repo


def _detail(repo: Path, name: str) -> str:
    return branch_safety.classify_branch(repo, name, protected_ref="main").detail


def test_delete_branch_names_the_submodule(wrapper: Path) -> None:
    detail = _detail(wrapper, "topic")

    assert "does not resolve to a local branch" in detail
    assert "submodule libs/fork" in detail
    assert "no daemon route" in detail


def test_a_vote_request_names_the_submodule(wrapper: Path) -> None:
    with pytest.raises(RemovalNotFiled, match="submodule libs/fork"):
        file_removal(wrapper, BranchesConfig(), "topic")


def test_a_name_nothing_has_stays_a_plain_no(wrapper: Path) -> None:
    assert _detail(wrapper, "typo") == "does not resolve to a local branch"


def test_a_worktree_of_the_submodule_is_named_with_its_command(
    wrapper: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fork = wrapper / "libs" / "fork"
    git(fork, "worktree", "add", "--quiet", str(wrapper / "untracked" / "wt-fork"), "topic")

    run_reap(wrapper, only=["wt-fork"])

    out = capsys.readouterr().out
    assert "No agent worktree named 'wt-fork'" in out
    assert "submodule libs/fork" in out
    assert f"--project-root {fork}" in out
    assert "--only wt-fork" in out


def test_a_project_without_submodules_is_asked_nothing_more(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)

    assert submodule_with_branch(repo, "topic") is None
    assert submodule_with_worktree(repo, "wt") is None


def test_a_submodule_never_checked_out_is_passed_over(wrapper: Path) -> None:
    git(wrapper, "submodule", "deinit", "--force", "--quiet", "libs/fork")

    assert submodule_with_branch(wrapper, "topic") is None
    assert submodule_with_worktree(wrapper, "topic") is None
