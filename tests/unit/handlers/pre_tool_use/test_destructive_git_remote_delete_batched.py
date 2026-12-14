"""#153: a many-branch remote delete is judged with ONE live `git ls-remote --heads` per remote.

The per-branch `ls-remote` made a 37-branch delete exceed the handler's dispatch
budget. The owner model reads every head of the remote once (`live_heads`) and judges
the whole batch against it, so these tests run real git against a bare origin and count
the calls made, not wall time.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import commit_content, run_git

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_delete_decision, remote_branch_proof
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.git_repo import run_git as run_git_in_repo

_real_run_git: Callable[..., subprocess.CompletedProcess[str]] = run_git_in_repo
_MODULES: tuple[Any, ...] = (destructive_git, remote_branch_proof, branch_delete_decision)


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


class _Spy:
    """The real git, recording every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return _real_run_git(cwd, *args, **kwargs)

    @property
    def head_listings(self) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[0] == "ls-remote" and "--heads" in c]


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> _Spy:
    recorder = _Spy()
    for module in _MODULES:
        monkeypatch.setattr(module, "run_git", recorder)
    return recorder


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin: `main` holds one commit; `a` and `c` sit at its tip."""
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
    run_git(work, "push", "origin", "main:refs/heads/a", "main:refs/heads/c")
    run_git(work, "fetch", "origin")
    return work


def _merged(clone: Path, count: int) -> list[str]:
    names = [f"b{i}" for i in range(count)]
    run_git(clone, "push", "origin", *[f"main:refs/heads/{n}" for n in names])
    run_git(clone, "fetch", "origin")
    return names


def _handle(command: str, cwd: Path) -> Any:
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    return DestructiveGitHandler().handle(hook_input)


def _problems(reason: str | None) -> str:
    """The verdict's own refusal text (the first fire also carries the rule's verbose text)."""
    assert reason is not None
    return reason[reason.index("Not deleted: ") :]


def test_many_branches_cost_one_ls_remote(clone: Path, spy: _Spy) -> None:
    names = _merged(clone, 40)
    result = _handle("git push origin --delete " + " ".join(names), clone)
    assert result.decision == "allow", result.reason
    assert len(spy.head_listings) == 1
    assert spy.head_listings[0] == ("ls-remote", "--heads", "origin")


def test_a_chain_of_deletes_is_refused_naming_the_canonical_form(clone: Path, spy: _Spy) -> None:
    result = _handle("git push origin --delete a c && git push other --delete a c", clone)
    assert result.decision == "deny"
    assert "git push <remote> --delete <branch>" in (result.reason or "")
    assert spy.head_listings == []


def test_one_differing_tip_denies_and_names_the_branch(clone: Path) -> None:
    run_git(clone, "checkout", "-q", "-b", "stale", "main")
    run_git(clone, "push", "origin", "stale")
    run_git(clone, "fetch", "origin")
    # The remote is ahead of the last fetch: the tracking tip differs from the live one.
    commit_content(clone, "pushed after the fetch")
    run_git(clone, "push", "origin", "stale")
    run_git(clone, "update-ref", "refs/remotes/origin/stale", "main")
    run_git(clone, "checkout", "-q", "main")
    result = _handle("git push origin --delete a stale c", clone)
    assert result.decision == "deny"
    assert RuleID.GIT_PUSH_DELETE_REMOTE in (result.reason or "")
    assert "the live remote tip of stale differs from its tracking ref" in (result.reason or "")
    assert "the live remote tip of a " not in (result.reason or "")


def test_a_branch_missing_from_the_listing_is_denied(clone: Path) -> None:
    result = _handle("git push origin --delete a gone", clone)
    assert result.decision == "deny"
    assert "gone" in _problems(result.reason)


def test_a_failed_or_timed_out_listing_denies_every_branch(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "ls-remote":
            return subprocess.CompletedProcess(args=[], returncode=124, stdout="", stderr="")
        return _real_run_git(cwd, *args, **kwargs)

    for module in _MODULES:
        monkeypatch.setattr(module, "run_git", failing)
    result = _handle("git push origin --delete a c", clone)
    assert result.decision == "deny"
    assert "Not deleted:" in (result.reason or "")


def test_a_prefix_of_another_branch_is_matched_exactly(clone: Path) -> None:
    # `feat-2` is merged and live; `feat` was never pushed, so it cannot borrow feat-2's tip.
    run_git(clone, "push", "origin", "main:refs/heads/feat-2")
    run_git(clone, "fetch", "origin")
    result = _handle("git push origin --delete feat feat-2", clone)
    assert result.decision == "deny"
    problems = _problems(result.reason)
    assert "feat" in problems
    assert "feat-2" not in problems


def test_a_foreign_ref_ending_in_the_name_does_not_count(clone: Path) -> None:
    run_git(clone, "push", "origin", "main:refs/other/refs/heads/zz")
    run_git(clone, "fetch", "origin", "+refs/other/*:refs/remotes/origin/other/*")
    assert _handle("git push origin --delete zz", clone).decision == "deny"


def test_a_huge_delete_is_judged_in_one_listing(clone: Path, spy: _Spy) -> None:
    names = _merged(clone, 300)
    result = _handle("git push origin --delete " + " ".join(names), clone)
    assert result.decision == "allow", result.reason
    assert len(spy.head_listings) == 1
