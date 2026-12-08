"""Issue #485: R-GIT-PUSH-DELETE-REMOTE names stale remote-tracking refs in its denial.

The merge proof reads remote-tracking refs, which are only as fresh as the last fetch.
A branch merged on the remote since then is still denied (the guard never fetches,
and an unproven branch is never allowed), but the denial says the remote default has
moved and offers `git fetch <remote>`; when the live check cannot run it says the
judgement rests on the last fetch. A tracking default that is current adds nothing.
"""

from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import commit_content, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import remote_branch_proof
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils import remote_refs


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _handler() -> DestructiveGitHandler:
    handler = DestructiveGitHandler()
    handler._branches = BranchesConfig()
    return handler


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _identify(repo: Path) -> None:
    run_git(repo, "config", "user.email", "t@example.invalid")
    run_git(repo, "config", "user.name", "Tester")
    run_git(repo, "config", "commit.gpgsign", "false")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """origin has `main` and an unmerged `feature`; the clone's tracking refs are current."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    _identify(work)
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    run_git(work, "checkout", "-b", "feature")
    commit_content(work, "only on feature")
    run_git(work, "push", "-u", "origin", "feature")
    run_git(work, "checkout", "main")
    run_git(work, "fetch", "origin")
    return work


def _problems(reason: str | None) -> str:
    """The proof's own problem text: the first fire also carries the rule's verbose text."""
    assert reason is not None
    start = reason.index("Not deleted: ")
    return reason[start : reason.index(". A remote branch that is already merged", start)]


def _merge_on_the_remote(tmp_path: Path) -> None:
    """Merge `feature` into origin's `main` from another clone: `work` does not fetch."""
    other = tmp_path / "other"
    run_git(tmp_path, "clone", "--quiet", str(tmp_path / "origin.git"), str(other))
    _identify(other)
    run_git(other, "merge", "--no-ff", "-m", "Merge feature", "origin/feature")
    run_git(other, "push", "origin", "main")


def test_a_branch_merged_on_the_remote_since_the_fetch_is_denied_with_the_fetch_hint(
    clone: Path, tmp_path: Path
) -> None:
    _merge_on_the_remote(tmp_path)
    result = _handler().handle(_input("git push origin --delete feature", clone))
    assert result.decision == "deny"
    assert RuleID.GIT_PUSH_DELETE_REMOTE in (result.reason or "")
    problems = _problems(result.reason)
    assert "`feature` is not merged into `main`" in problems
    assert "differs from your tracking ref" in problems
    assert "`git fetch origin`" in problems


def test_a_failed_live_check_is_denied_with_the_generic_caveat(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = remote_refs.RemoteRefs("origin", failure="timed out")
    monkeypatch.setattr(remote_branch_proof, "list_remote_refs", lambda *_a, **_k: failed)
    result = _handler().handle(_input("git push origin --delete feature", clone))
    assert result.decision == "deny"
    problems = _problems(result.reason)
    assert "as of the last fetch" in problems
    assert "`git fetch origin`" in problems
    assert "differs from your tracking ref" not in problems


def test_a_genuinely_unmerged_branch_gets_no_misleading_fetch_hint(clone: Path) -> None:
    result = _handler().handle(_input("git push origin --delete feature", clone))
    assert result.decision == "deny"
    problems = _problems(result.reason)
    assert "`feature` is not merged into `main`" in problems
    assert "fetch" not in problems


def test_the_rule_text_explains_staleness() -> None:
    rule = {r.rule_id: r for r in DestructiveGitHandler().get_rules()}[
        RuleID.GIT_PUSH_DELETE_REMOTE
    ]
    assert "as of the last fetch" in rule.verbose
    assert "git fetch <remote>" in rule.verbose
