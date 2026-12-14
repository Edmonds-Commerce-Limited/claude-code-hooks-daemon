"""R-GIT-PUSH-DELETE-REMOTE: an unmerged branch whose every file exists on main is deletable.

The proof is the shared `prove_remote_merged` surviving-content tier. A branch with a
file found nowhere else stays human-only, and a branch deleted in the same command
(or in a chained second push) never vouches for another's content.
"""

from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`dup` and `novel` are unmerged; main holds dup's file but not novel's."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    for name in ("dup", "novel"):
        run_git(work, "checkout", "-q", "-b", name, "main")
        (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        run_git(work, "add", f"{name}.txt")
        run_git(work, "commit", "-m", name)
        run_git(work, "push", "-u", "origin", name)
        run_git(work, "checkout", "-q", "main")
    # Main gets dup's file by an independent commit (not a merge of dup).
    (work / "dup.txt").write_text("dup\n", encoding="utf-8")
    run_git(work, "add", "dup.txt")
    run_git(work, "commit", "-m", "same file, independent commit")
    run_git(work, "push", "origin", "main")
    run_git(work, "fetch", "origin")
    return work


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _denied_as_unmerged(result: Any, name: str) -> None:
    assert result.decision == "deny"
    assert result.reason is not None
    assert f"{name} is neither merged into the default" in result.reason
    assert "surviving ref" not in result.reason


def test_an_unmerged_branch_whose_file_exists_on_main_is_denied(clone: Path) -> None:
    """The same file at the same path on main is no proof: only ancestry counts."""
    result = DestructiveGitHandler().handle(_input("git push origin --delete dup", clone))
    _denied_as_unmerged(result, "dup")


@pytest.fixture
def line_clone(clone: Path) -> Path:
    """`release/1` is built on `feat` (so it holds feat's tip); `done` is merged into main."""
    run_git(clone, "checkout", "-q", "-b", "feat", "main")
    (clone / "feat.txt").write_text("feat\n", encoding="utf-8")
    run_git(clone, "add", "feat.txt")
    run_git(clone, "commit", "-m", "feat")
    run_git(clone, "push", "-u", "origin", "feat")
    run_git(clone, "checkout", "-q", "-b", "release/1", "feat")
    (clone / "shared.txt").write_text("shared\n", encoding="utf-8")
    run_git(clone, "add", "shared.txt")
    run_git(clone, "commit", "-m", "release/1 work")
    run_git(clone, "push", "-u", "origin", "release/1")
    run_git(clone, "checkout", "-q", "main")
    run_git(clone, "push", "origin", "main:refs/heads/done")
    run_git(clone, "fetch", "origin")
    return clone


def _lines_handler() -> DestructiveGitHandler:
    handler = DestructiveGitHandler()
    handler._branches = BranchesConfig(integration_lines=["release/*"])
    return handler


def test_a_live_line_holding_the_branch_vouches_when_it_is_not_deleted(line_clone: Path) -> None:
    result = _lines_handler().handle(_input("git push origin --delete feat", line_clone))
    assert result.decision == "allow", result.reason


def test_chained_pushes_deleting_a_branch_and_its_vouching_line_are_denied(
    line_clone: Path,
) -> None:
    """Two deletes in one command are refused: only one plain `git push` is judged."""
    command = "git push origin :feat && git push origin :release/1"
    result = _lines_handler().handle(_input(command, line_clone))
    assert result.decision == "deny"
    assert result.reason is not None
    assert "git push <remote> --delete <branch>" in result.reason


def test_one_colon_form_push_deleting_a_branch_and_its_vouching_line_is_refused(
    line_clone: Path,
) -> None:
    """The batch is judged together: a line deleted in the same push vouches for nothing."""
    result = _lines_handler().handle(_input("git push origin :feat :release/1", line_clone))
    _denied_as_unmerged(result, "feat")
    assert "not yet merged into the default" in (result.reason or "")


def test_one_colon_form_push_is_allowed_when_each_branch_has_its_own_proof(
    line_clone: Path,
) -> None:
    """`feat` is held by the line that stays, `done` is an ancestor of main."""
    result = _lines_handler().handle(_input("git push origin :feat :done", line_clone))
    assert result.decision == "allow", result.reason


def test_one_colon_form_push_is_refused_when_one_branch_has_no_proof(line_clone: Path) -> None:
    result = _lines_handler().handle(_input("git push origin :feat :novel", line_clone))
    _denied_as_unmerged(result, "novel")
    assert "feat is neither" not in (result.reason or "")


def test_a_branch_with_a_file_found_nowhere_else_is_denied_as_unmerged(clone: Path) -> None:
    result = DestructiveGitHandler().handle(_input("git push origin --delete novel", clone))
    _denied_as_unmerged(result, "novel")
