"""An AGENT branch's own remote copy never proves a local delete (GitHub #817).

The own-copy proof is for the typed ``delete-branch`` route and a non-agent branch. An
agent branch whose only proof is its own copy is unproven everywhere: ``delete-branch``
refuses and names the vote, ``branch-reject request`` accepts it for review, and the
sub-agent-stop filing files it, so the three routes agree and no branch loops between
"send it for a vote" and "it is proven, nothing needs a review". The automatic cleanup
reads no listing and never receives the own-copy proof.

Real git with a bare origin; nothing outside ``tmp_path`` is touched.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core import branch_removal_request as removal
from claude_code_hooks_daemon.core.branch_delete_decision import decide_deletions
from claude_code_hooks_daemon.daemon.branch_safety import TIER_UNPROVEN
from claude_code_hooks_daemon.daemon.cli import cmd_branch_reject_request, cmd_delete_branch

AGENT = "agent-abc123-x1"


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin; ``wip`` and the agent branch are pushed at their tips."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    for name in ("wip", AGENT):
        run_git(work, "checkout", "-q", "-b", name, "main")
        (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        run_git(work, "add", f"{name}.txt")
        run_git(work, "commit", "-m", name)
        run_git(work, "push", "-u", "origin", name)
    run_git(work, "checkout", "-q", "main")
    return work


def _delete_args(repo: Path, name: str) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=repo,
        branches=[name],
        protected_ref=None,
        dry_run=False,
        format="text",
        remote_only=False,
    )


def _request_args(repo: Path, name: str) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=repo, branch=name, format="json", reasons="superseded by the rewrite"
    )


def _branch_list(repo: Path, name: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "branch", "--list", name],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def test_delete_branch_refuses_an_agent_branch_at_its_own_copy_and_names_the_vote(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_delete_args(clone, AGENT)) == 1
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "unproven" in text
    assert "branch-reject request" in text
    assert "--reasons" in text
    assert _branch_list(clone, AGENT)


def test_branch_reject_request_accepts_the_agent_branch_as_needing_a_review(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_branch_reject_request(_request_args(clone, AGENT))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "nothing needs a review" not in captured.err
    assert json.loads(captured.out)["requests"]
    assert _branch_list(clone, AGENT)


def test_the_sub_agent_stop_filing_files_the_agent_branch(clone: Path) -> None:
    filed = removal.file_removal(clone, BranchesConfig(), AGENT)
    assert filed.nonces
    assert _branch_list(clone, AGENT)


def test_a_non_agent_branch_at_its_own_copy_still_deletes(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_delete_args(clone, "wip")) == 0
    assert "own remote copy origin/wip" in capsys.readouterr().out
    assert not _branch_list(clone, "wip")


def test_the_cleanup_classification_never_gets_the_own_copy_proof(clone: Path) -> None:
    """No listing is read by the cleanup, so the decision must not be asked for the proof."""
    with patch(
        "claude_code_hooks_daemon.daemon.branch_safety.decide_deletions", wraps=decide_deletions
    ) as spy:
        verdict = branch_cleanup._classify(clone, "wip", ["origin/main"], [])
    assert spy.call_args is not None
    assert spy.call_args.kwargs.get("own_copy_proves") is False
    assert verdict.tier == TIER_UNPROVEN
    assert _branch_list(clone, "wip")


def test_the_cleanup_classification_of_an_agent_branch_is_unproven(clone: Path) -> None:
    verdict = branch_cleanup._classify(clone, AGENT, ["origin/main"], [])
    assert verdict.tier == TIER_UNPROVEN
