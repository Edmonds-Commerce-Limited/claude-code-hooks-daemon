"""``branch-reject completed`` on the command line (GitHub #1137)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.daemon.cli import build_parser

SHA = "a" * 40


@pytest.fixture
def work(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "branch", "feat")
    return work


@pytest.mark.parametrize("scope", [[], ["--remote-only"]])
def test_a_branch_no_vote_kept_is_refused(
    work: Path, capsys: pytest.CaptureFixture[str], scope: list[str]
) -> None:
    args = build_parser().parse_args(
        [
            "--project-root",
            str(work),
            "branch-reject",
            "completed",
            "feat",
            *scope,
            "--commit",
            f"example/other@{SHA}",
            "--reason",
            "ported",
        ]
    )
    assert args.func(args) == 1
    assert "no standing completion record" in capsys.readouterr().err


def test_the_commit_and_the_reason_are_required() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["branch-reject", "completed", "feat"])
