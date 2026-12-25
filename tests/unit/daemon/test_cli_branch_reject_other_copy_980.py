"""One vote is enough for both copies of a branch when the local one goes first (GitHub #980)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from tests.unit.core.test_branch_reject_remote import (
    PR,
    REMOTE,
    FakeGh,
    _git,
    _pr,
    _tip,
    origin_and_clone,
)

from claude_code_hooks_daemon.core import branch_reject_remote
from claude_code_hooks_daemon.daemon.cli import cmd_branch_reject_request, cmd_delete_branch

__all__ = ["origin_and_clone"]

_ADVICE = (
    "Delete it before the remote copy, while it needs no vote: hooks-daemon delete-branch novel"
)


@pytest.fixture
def project(origin_and_clone: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    """``novel`` is local and on the remote, both at one commit."""
    work = origin_and_clone[1]
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(work, "branch", "--no-track", "novel", f"{REMOTE}/novel")
    gh = FakeGh([_pr(oid=_tip(work))])
    monkeypatch.setattr(branch_reject_remote, "pr_runner", lambda _repo: gh)
    return work


def _request_remote(
    project: Path, capsys: pytest.CaptureFixture[str], form: str = "json"
) -> tuple[str, str]:
    args = argparse.Namespace(
        project_root=project,
        branch="novel",
        format=form,
        remote_only=True,
        reasons="superseded by the merged rewrite",
    )
    code = cmd_branch_reject_request(args)
    out, err = capsys.readouterr()
    assert code == 0, err
    return out, err


@pytest.mark.parametrize("form", ["json", "text"])
def test_the_vote_on_the_remote_copy_says_to_delete_the_local_one_first(
    project: Path, capsys: pytest.CaptureFixture[str], form: str
) -> None:
    out, err = _request_remote(project, capsys, form)
    assert _ADVICE in err
    if form == "json":
        assert json.loads(out)["pr_number"] == PR


def test_the_advised_command_needs_no_vote(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = argparse.Namespace(
        project_root=project,
        branches=["novel"],
        protected_ref=None,
        dry_run=False,
        format="text",
        remote_only=False,
    )
    assert cmd_delete_branch(args) == 0, capsys.readouterr()
    assert _git(project, "branch", "--list", "novel").strip() == ""


def test_a_local_branch_at_another_commit_is_not_named(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(project, "checkout", "-q", "novel")
    (project / "src" / "novel.py").write_text("x = 2\n", encoding="utf-8")
    _git(project, "commit", "-q", "-am", "one more")
    _git(project, "checkout", "-q", "main")
    assert _ADVICE not in _request_remote(project, capsys)[1]


def test_a_remote_copy_without_a_local_branch_says_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(project, "branch", "-D", "novel")
    assert _ADVICE not in _request_remote(project, capsys)[1]
