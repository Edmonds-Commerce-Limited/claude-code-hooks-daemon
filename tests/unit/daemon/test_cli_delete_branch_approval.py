"""``delete-branch --remote-only --approval``: a verified human approval route (Plan 00665 A6)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout, run_git

from claude_code_hooks_daemon.core import branch_approved_delete
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_delete_branch
from claude_code_hooks_daemon.utils.human_approval import ApprovalCite

_EXIT_REFUSED = 1
_EXIT_USAGE = 2
EVENT_ID = "$" + "A" * 43


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`pub` is unmerged and published; `keeper` holds its tip."""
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
    run_git(work, "checkout", "-q", "-b", "pub", "main")
    (work / "pub.txt").write_text("pub\n", encoding="utf-8")
    run_git(work, "add", "pub.txt")
    run_git(work, "commit", "-m", "pub")
    run_git(work, "push", "-u", "origin", "pub")
    run_git(work, "checkout", "-q", "-b", "keeper", "pub")
    (work / "more.txt").write_text("more\n", encoding="utf-8")
    run_git(work, "add", "more.txt")
    run_git(work, "commit", "-m", "more")
    run_git(work, "push", "-u", "origin", "keeper")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "fetch", "origin")
    return work


def _out(work: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _args(repo: Path, tip: str | None, **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "branches": ["pub"],
        "protected_ref": None,
        "dry_run": False,
        "format": "text",
        "remote_only": True,
        "approval": EVENT_ID,
        "approval_team": "team-a",
        "approved_tip": tip,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


@pytest.fixture(autouse=True)
def _bus(monkeypatch: pytest.MonkeyPatch) -> list[tuple[ApprovalCite, str]]:
    """The bus seam: every ask is recorded and answered as a declared human's line."""
    asked: list[tuple[ApprovalCite, str]] = []

    def verify(cite: ApprovalCite, digest: str) -> str | None:
        asked.append((cite, digest))
        return None

    monkeypatch.setattr(cli, "_approval_verifier", lambda: verify)
    return asked


def test_the_flags_are_parsed() -> None:
    args = build_parser().parse_args(
        [
            "delete-branch",
            "--remote-only",
            "--approval",
            EVENT_ID,
            "--approval-team",
            "team-a",
            "--tip",
            "a" * 40,
            "pub",
        ]
    )
    assert (args.approval, args.approval_team, args.approved_tip) == (EVENT_ID, "team-a", "a" * 40)


def test_an_approved_unmerged_branch_is_deleted_without_a_restore_line(
    clone: Path, capsys: pytest.CaptureFixture[str], _bus: list[tuple[ApprovalCite, str]]
) -> None:
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip)) == 0
    out = capsys.readouterr().out
    assert f"Deleted remote branch origin/pub at {tip[:12]}" in out
    assert "git push" not in out
    assert "Restore" not in out
    assert "refs/heads/pub" not in _out(clone, "ls-remote", "--heads", "origin")
    assert _bus == [
        (
            ApprovalCite("team-a", EVENT_ID),
            branch_approved_delete.statement_digest(
                branch_approved_delete.approval_statement("origin", "pub", tip)
            ),
        )
    ]


def test_a_second_use_of_the_approval_is_refused(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip)) == 0
    run_git(clone, "push", "origin", f"{tip}:refs/heads/pub")
    assert cmd_delete_branch(_args(clone, tip)) == _EXIT_REFUSED
    assert "already used" in capsys.readouterr().err
    assert "refs/heads/pub" in _out(clone, "ls-remote", "--heads", "origin")


def test_an_unverified_line_is_refused(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_approval_verifier", lambda: lambda cite, digest: "not a human")
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip)) == _EXIT_REFUSED
    assert "not a human" in capsys.readouterr().err
    assert "refs/heads/pub" in _out(clone, "ls-remote", "--heads", "origin")


def test_a_short_tip_is_refused(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip[:12])) == _EXIT_REFUSED
    assert "40-hex" in capsys.readouterr().err


@pytest.mark.parametrize(
    "overrides",
    [
        {"approval_team": None},
        {"approved_tip": None},
        {"branches": ["pub", "keeper"]},
        {"dry_run": True},
        {"protected_ref": "main"},
    ],
)
def test_an_incomplete_request_is_a_usage_error(
    clone: Path, overrides: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip, **overrides)) == _EXIT_USAGE
    assert "refs/heads/pub" in _out(clone, "ls-remote", "--heads", "origin")


def test_the_approval_flags_need_remote_only(clone: Path) -> None:
    tip = _out(clone, "rev-parse", "origin/pub")
    assert cmd_delete_branch(_args(clone, tip, remote_only=False)) == _EXIT_USAGE
