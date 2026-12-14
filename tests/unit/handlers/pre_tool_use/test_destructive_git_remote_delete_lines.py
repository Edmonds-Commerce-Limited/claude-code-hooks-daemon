"""Plan 00558 (DESIGN.md section 7): integration lines in R-GIT-PUSH-DELETE-REMOTE.

A remote branch is provably merged when its remote-tracking tip is an ancestor of the
default branch OR of any integration line (`branches.integration_lines`). The default,
the lines themselves, exempt names and protected names are refused outright, whatever
the proof. The proof is one `git for-each-ref --merged` per target, never one
`merge-base` per branch, and the live `ls-remote` stays one call per remote.
"""

import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import commit_content, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import branch_delete_decision, remote_branch_proof
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.git_repo import run_git as run_git_in_repo

_LINES = BranchesConfig(integration_lines=["release/*"], exempt=["keep/*"])


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _handler(branches: BranchesConfig = _LINES) -> DestructiveGitHandler:
    handler = DestructiveGitHandler()
    handler._branches = branches
    return handler


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """origin has `main`, `release/x` one commit ahead, and `feature` at release/x's tip."""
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
    run_git(work, "checkout", "-b", "release/x")
    commit_content(work, "only on the release line")
    run_git(work, "push", "-u", "origin", "release/x")
    run_git(work, "push", "origin", "release/x:refs/heads/feature")
    run_git(work, "push", "origin", "release/x:refs/heads/keep/me")
    run_git(work, "push", "origin", "release/x:refs/heads/develop")
    run_git(work, "checkout", "main")
    run_git(work, "fetch", "origin")
    return work


def test_a_branch_merged_only_into_an_integration_line_is_allowed(clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete feature", clone))
    assert result.decision == "allow"


def test_a_release_line_holds_a_branch_even_with_no_integration_line_configured(
    clone: Path,
) -> None:
    """`release/*` is always a holder: `feature` sits at release/x's tip, so it may go."""
    result = _handler(BranchesConfig()).handle(_input("git push origin --delete feature", clone))
    assert result.decision == "allow", result.reason


def test_a_branch_held_only_by_ordinary_branches_is_denied(clone: Path) -> None:
    """`twin` shares its tip with `copy`, a work branch: no proof, whatever holds it."""
    run_git(clone, "checkout", "-b", "twin", "main")
    commit_content(clone, "only on twin")
    run_git(clone, "push", "origin", "twin", "twin:refs/heads/copy")
    run_git(clone, "checkout", "main")
    run_git(clone, "fetch", "origin")
    result = _handler().handle(_input("git push origin --delete twin", clone))
    assert result.decision == "deny"
    assert "twin is neither merged into the default" in (result.reason or "")


def _stack(clone: Path) -> None:
    """`inner` and `outer` (inner plus one commit), neither merged to main or a line."""
    run_git(clone, "checkout", "-b", "inner", "main")
    commit_content(clone, "inner work")
    run_git(clone, "push", "origin", "inner")
    run_git(clone, "checkout", "-b", "outer")
    commit_content(clone, "outer work")
    run_git(clone, "push", "origin", "outer")
    run_git(clone, "checkout", "main")
    run_git(clone, "fetch", "origin")


@pytest.mark.parametrize(
    "command",
    [
        "git push origin --delete inner outer",
        "git push origin --delete inner refs/heads/outer",
        "git push origin --delete inner && git push origin :outer",
    ],
)
def test_a_survivor_deleted_by_the_same_command_does_not_vouch(clone: Path, command: str) -> None:
    """`inner` is held by `outer`, which never vouches, least of all when it goes too."""
    _stack(clone)
    result = _handler().handle(_input(command, clone))
    assert result.decision == "deny"


def test_a_branch_held_by_another_branch_is_denied_alone(clone: Path) -> None:
    _stack(clone)
    result = _handler().handle(_input("git push origin --delete inner", clone))
    assert result.decision == "deny"


def test_a_branch_that_is_the_only_holder_of_its_commit_is_denied_as_not_merged(
    clone: Path,
) -> None:
    run_git(clone, "checkout", "-b", "solo")
    commit_content(clone, "only on solo")
    run_git(clone, "push", "origin", "solo")
    run_git(clone, "checkout", "main")
    run_git(clone, "fetch", "origin")
    result = _handler(BranchesConfig()).handle(_input("git push origin --delete solo", clone))
    assert result.decision == "deny"
    assert "not merged" in (result.reason or "")


def test_an_unmerged_integration_line_is_denied_as_not_yet_merged(clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete release/x", clone))
    assert result.decision == "deny"
    assert "release/x" in (result.reason or "")
    assert "integration line" in (result.reason or "")
    assert "not yet merged into the default" in (result.reason or "")


@pytest.fixture
def merged_line_clone(clone: Path) -> Path:
    """`release/x` has been merged into `main` and `main` pushed."""
    run_git(clone, "merge", "--no-ff", "-m", "Merge release/x", "release/x")
    run_git(clone, "push", "origin", "main")
    run_git(clone, "fetch", "origin")
    return clone


def test_a_line_merged_into_the_default_branch_is_allowed(merged_line_clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete release/x", merged_line_clone))
    assert result.decision == "allow"


def test_a_merged_line_is_still_held_to_the_live_remote_tip(merged_line_clone: Path) -> None:
    run_git(merged_line_clone, "checkout", "release/x")
    commit_content(merged_line_clone, "pushed since the last fetch")
    run_git(merged_line_clone, "push", "origin", "release/x")
    run_git(merged_line_clone, "update-ref", "refs/remotes/origin/release/x", "release/x~1")
    run_git(merged_line_clone, "checkout", "main")
    result = _handler().handle(_input("git push origin --delete release/x", merged_line_clone))
    assert result.decision == "deny"
    assert "remote tip" in (result.reason or "")


def test_a_line_merged_only_into_another_line_is_denied(clone: Path) -> None:
    run_git(clone, "checkout", "-b", "release/y", "release/x")
    commit_content(clone, "only on release/y")
    run_git(clone, "push", "-u", "origin", "release/y")
    run_git(clone, "checkout", "main")
    run_git(clone, "fetch", "origin")
    result = _handler().handle(_input("git push origin --delete release/x", clone))
    assert result.decision == "deny"
    assert "not yet merged into" in (result.reason or "")


def test_an_exempt_name_is_refused_although_merged(clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete keep/me", clone))
    assert result.decision == "deny"
    assert "exempt" in (result.reason or "")


def test_a_protected_name_is_refused_although_merged(clone: Path) -> None:
    result = _handler().handle(_input("git push origin :develop", clone))
    assert result.decision == "deny"
    assert "protected" in (result.reason or "")


def test_the_default_branch_is_refused_and_named_as_the_default(clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete main", clone))
    assert result.decision == "deny"
    assert "default branch" in (result.reason or "")


def test_the_handler_declares_the_branches_attribute_with_model_defaults() -> None:
    assert DestructiveGitHandler()._branches == BranchesConfig()


# --- call shape, with git stubbed --------------------------------------------------

_real_run_git: Callable[..., subprocess.CompletedProcess[str]] = run_git_in_repo
_MODULES: tuple[Any, ...] = (destructive_git, remote_branch_proof, branch_delete_decision)


class _Spy:
    """The real git, recording every call; ``fail`` makes one verb return exit 128."""

    def __init__(self, fail: str | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._fail = fail

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if self._fail is not None and args[0] == self._fail:
            return subprocess.CompletedProcess(args=[], returncode=128, stdout="", stderr="")
        return _real_run_git(cwd, *args, **kwargs)

    def count(self, verb: str, flag: str | None = None) -> int:
        return sum(1 for c in self.calls if c[0] == verb and (flag is None or flag in c))


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Callable[[str | None], _Spy]:
    def _install(fail: str | None = None) -> _Spy:
        recorder = _Spy(fail)
        for module in _MODULES:
            monkeypatch.setattr(module, "run_git", recorder)
        return recorder

    return _install


def _merged_branches(clone: Path, count: int) -> list[str]:
    """``count`` branches at main's tip (so ancestors of it), pushed in one push."""
    names = [f"b{i}" for i in range(count)]
    run_git(clone, "push", "origin", *[f"main:refs/heads/{n}" for n in names])
    run_git(clone, "fetch", "origin")
    return names


def test_forty_branches_cost_one_live_listing_and_one_ref_read(
    clone: Path, spy: Callable[[str | None], _Spy]
) -> None:
    few_names = _merged_branches(clone, 2)
    few = spy(None)
    command = "git push origin --delete " + " ".join(few_names)
    assert _handler().handle(_input(command, clone)).decision == "allow"
    names = _merged_branches(clone, 40)
    many = spy(None)
    assert (
        _handler().handle(_input("git push origin --delete " + " ".join(names), clone)).decision
        == "allow"
    )
    assert many.count("ls-remote", "--heads") == few.count("ls-remote", "--heads") == 1
    assert many.count("ls-remote") == few.count("ls-remote")
    assert many.count("rev-parse", "--show-toplevel") == 1  # resolved once for all 40
    # Each branch's ancestry is its own local probe (no network); the remote is read once.
    assert many.count("for-each-ref") == few.count("for-each-ref")


def test_forty_branches_are_judged_within_the_dispatch_budget(clone: Path) -> None:
    names = _merged_branches(clone, 40)
    command = "git push origin --delete " + " ".join(names)
    started = time.monotonic()
    result = _handler().handle(_input(command, clone))
    elapsed_ms = (time.monotonic() - started) * 1000
    assert result.decision == "allow", result.reason
    assert elapsed_ms < Timeout.HOOK_DISPATCH


def test_a_for_each_ref_failure_denies(clone: Path, spy: Callable[[str | None], _Spy]) -> None:
    names = _merged_branches(clone, 1)
    spy("for-each-ref")
    result = _handler().handle(_input(f"git push origin --delete {names[0]}", clone))
    assert result.decision == "deny"
    assert "Not deleted:" in (result.reason or "")


def test_a_failed_live_listing_denies(clone: Path, spy: Callable[[str | None], _Spy]) -> None:
    names = _merged_branches(clone, 1)
    spy("ls-remote")
    result = _handler().handle(_input(f"git push origin --delete {names[0]}", clone))
    assert result.decision == "deny"
