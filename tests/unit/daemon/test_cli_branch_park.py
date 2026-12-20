"""`hooks-daemon branch-park` (Plan 00558 Task 4.3): the verb's arguments, output and exit codes."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    read_labels,
    write_labels,
)
from claude_code_hooks_daemon.core.branch_park import EXIT_PARKED_NOT_PUSHED
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_park


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "user.email", "t@example.com")
    bare = tmp_path / "none.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(bare)], check=True, timeout=git_setup_timeout()
    )
    _git(tmp_path, "remote", "add", "origin", str(bare))
    (tmp_path / "f").write_text("f")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "branch", "work")
    return tmp_path


def _publish(project: Path) -> None:
    """Publish ``work``: a park only updates a branch that is already on the remote."""
    _git(project, "push", "-q", "origin", "work")


#: The opt-in a test of the committed (and pushed) park asks for; neither is the default.
_COMMIT_AND_PUSH = ("--commit", "--push")


def test_a_plain_park_leaves_the_tip_and_the_remote_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#391: with no flag and no config, branch-park records the park and writes nothing."""
    _publish(project)
    tip = _git(project, "rev-parse", "work")
    remote = _git(project, "ls-remote", "--heads", "origin", "work")
    assert _run(project, "work", "--reason", "waiting") == 0
    assert _git(project, "rev-parse", "work") == tip
    assert _git(project, "ls-remote", "--heads", "origin", "work") == remote
    assert _git(project, "config", "--get", "branch.work.hooksDaemonParkedReason") == "waiting"
    assert _run(project, "work", "--clear") == 0
    assert _git(project, "rev-parse", "work") == tip


def test_a_clear_undoes_the_parked_label_a_no_commit_park_staged(project: Path) -> None:
    """#947: the tip never moves, so a stale `parked` label would be trusted until SessionStart."""
    _publish(project)
    labels = project / LABELS_RELATIVE_PATH
    write_labels(
        labels, [{"name": "work", "group": "live", "local_tip": _git(project, "rev-parse", "work")}]
    )
    assert _run(project, "work", "--reason", "waiting") == 0
    assert read_labels(labels)["work"]["group"] == "parked"
    assert _run(project, "work", "--clear") == 0
    assert read_labels(labels)["work"]["group"] != "parked"


def _run(project: Path, *argv: str) -> int:
    args = build_parser().parse_args(["--project-root", str(project), "branch-park", *argv])
    args.project_root = project
    return cmd_branch_park(args)


def test_park_reports_a_failed_push_with_retry(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _publish(project)
    _git(project, "remote", "set-url", "origin", str(project / "missing.git"))
    assert _run(project, "work", "--reason", "waiting", *_COMMIT_AND_PUSH) == EXIT_PARKED_NOT_PUSHED
    out = capsys.readouterr().out
    assert "Parked work" in out and "Retry: git push origin work" in out
    assert "Parked-Reason: waiting" in _git(project, "log", "-1", "--format=%B", "work")


def test_clear_with_reason_is_a_usage_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(project, "work", "--clear", "--reason", "x") == 2
    assert "--clear takes no --reason" in capsys.readouterr().err


def test_missing_reason_exits_one(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "work") == 1
    assert "reason" in capsys.readouterr().err


def test_a_same_reason_repark_exits_two(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "work", "--reason", "w") == 0
    capsys.readouterr()
    assert _run(project, "work", "--reason", "w") == 2
    assert "new reason" in capsys.readouterr().err


def test_a_plain_clear_of_a_pushed_trailer_park_unparks_the_remote_too(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review finding 3: a park made before the no-commit default (a pushed trailer
    commit) must not be left parked on the remote by a plain `--clear`."""
    _publish(project)
    assert _run(project, "work", "--reason", "waiting", *_COMMIT_AND_PUSH) == 0
    assert _run(project, "work", "--clear") == 0
    local = _git(project, "rev-parse", "work")
    assert "Unparked:" in _git(project, "log", "-1", "--format=%B", "work")
    assert _git(project, "ls-remote", "--heads", "origin", "work").split()[0] == local


def test_a_plain_clear_unparks_the_push_remote_the_park_went_to(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Confirming review: with branch.<name>.pushRemote set, the park was pushed there,
    so the clear must check (and push to) that remote, not branches.remote."""
    fork = tmp_path / "fork.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(fork)], check=True, timeout=git_setup_timeout()
    )
    _git(project, "remote", "add", "fork", str(fork))
    _git(project, "config", "branch.work.pushRemote", "fork")
    _git(project, "push", "-q", "fork", "work")
    assert _run(project, "work", "--reason", "waiting", *_COMMIT_AND_PUSH) == 0
    assert _run(project, "work", "--clear") == 0
    local = _git(project, "rev-parse", "work")
    assert "Unparked:" in _git(project, "log", "-1", "--format=%B", "work")
    assert _git(project, "ls-remote", "--heads", "fork", "work").split()[0] == local


def test_a_plain_clear_never_pushes_a_park_that_was_not_pushed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Re-review of finding 3: a clear pushes by default only when the remote already
    holds the park; otherwise it would publish work the agent chose not to push."""
    _publish(project)
    remote = _git(project, "ls-remote", "--heads", "origin", "work")
    _git(project, "checkout", "-q", "work")
    (project / "g").write_text("g")
    _git(project, "add", "g")
    _git(project, "commit", "-q", "-m", "unpushed work")
    _git(project, "checkout", "-q", "main")
    assert _run(project, "work", "--reason", "w", "--commit") == 0
    assert _run(project, "work", "--clear") == 0
    assert _git(project, "ls-remote", "--heads", "origin", "work") == remote


def test_a_plain_clear_follows_a_no_push_config(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _publish(project)
    remote = _git(project, "ls-remote", "--heads", "origin", "work")
    config = project / ".claude" / "hooks-daemon.yaml"
    config.write_text("version: '2.0'\nbranches:\n  park:\n    commit: true\n    push: false\n")
    assert _run(project, "work", "--reason", "w") == 0
    assert _run(project, "work", "--clear") == 0
    assert _git(project, "ls-remote", "--heads", "origin", "work") == remote


def test_clear_unparks(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(project, "work", "--reason", "w", "--commit") == 0
    assert _run(project, "work", "--clear", "--commit") == 0
    assert "Unparked:" in _git(project, "log", "-1", "--format=%B", "work")
    assert "Unparked work" in capsys.readouterr().out


def test_clear_on_a_merged_branch_names_both_valid_routes(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(project, "push", "-q", "origin", "main", "work")
    _git(project, "remote", "set-head", "origin", "main")
    before = _git(project, "rev-parse", "work")
    assert _run(project, "work", "--clear") == 0
    out = capsys.readouterr().out
    assert "delete-branch work" in out and "worktree-reap" in out
    assert _git(project, "rev-parse", "work") == before


def test_a_refused_push_exits_distinctly_and_names_git_reason_and_retry(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _publish(project)
    hook = project / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\necho 'gate: full-QA verdict required' >&2\nexit 1\n")
    hook.chmod(0o755)
    assert _run(project, "work", "--reason", "waiting", *_COMMIT_AND_PUSH) == EXIT_PARKED_NOT_PUSHED
    out = capsys.readouterr().out
    assert "parked locally, not pushed" in out
    assert "gate: full-QA verdict required" in out
    assert "git push origin work" in out
    assert _git(project, "config", "branch.work.hooksDaemonParkedReason") == "waiting"


def test_clear_says_the_park_record_is_cleared(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(project, "work", "--reason", "waiting")
    capsys.readouterr()
    assert _run(project, "work", "--clear") == 0
    assert "Park record cleared: work (waiting)" in capsys.readouterr().out


def test_an_unpublished_branch_is_parked_and_cleared_locally_with_a_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(project, "branch", "draft")
    assert _run(project, "draft", "--reason", "waiting", *_COMMIT_AND_PUSH) == 0
    out = capsys.readouterr().out
    assert "no origin/draft remote-tracking ref" in out and "stands in this clone only" in out
    assert _run(project, "draft", "--clear", *_COMMIT_AND_PUSH) == 0
    assert "no origin/draft remote-tracking ref" in capsys.readouterr().out
    assert "draft" not in _git(project, "ls-remote", "--heads", "origin")


def test_no_commit_records_the_park_and_pushes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _git(project, "rev-parse", "work")
    assert _run(project, "work", "--reason", "waiting", "--no-commit") == 0
    out = capsys.readouterr().out
    assert "this clone only" in out and "invisible to other checkouts" in out
    assert _git(project, "rev-parse", "work") == tip
    assert _git(project, "config", "--get", "branch.work.hooksDaemonParkedReason") == "waiting"
    assert _git(project, "ls-remote", "--heads", "origin", "work") == ""


def test_a_no_push_park_offers_no_push_command_for_an_unpublished_branch(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hint never names a remote the branch's own config keeps it off."""
    _git(project, "config", "branch.work.pushRemote", "no-public-push")
    assert _run(project, "work", "--reason", "waiting", "--no-push") == 0
    out = capsys.readouterr().out
    assert "git push" not in out
    assert "No push command is offered" in out and "no-public-push" in out


def test_a_no_push_park_names_the_branchs_own_push_remote(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = project / "other.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(other)], check=True, timeout=git_setup_timeout()
    )
    _git(project, "remote", "add", "mirror", str(other))
    _git(project, "push", "-q", "mirror", "work")
    _git(project, "config", "branch.work.pushRemote", "mirror")
    assert _run(project, "work", "--reason", "waiting", "--no-push") == 0
    out = capsys.readouterr().out
    assert "Push later: git push mirror work" in out
    assert "git push origin" not in out


def test_no_push_commits_but_does_not_push(project: Path) -> None:
    assert _run(project, "work", "--reason", "waiting", "--commit", "--no-push") == 0
    assert "Parked-Reason: waiting" in _git(project, "log", "-1", "--format=%B", "work")
    assert _git(project, "ls-remote", "--heads", "origin", "work") == ""


def test_config_key_sets_the_default_and_a_flag_overrides_it(project: Path) -> None:
    (project / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '2.0'\nbranches:\n  park:\n    commit: false\n", encoding="utf-8"
    )
    tip = _git(project, "rev-parse", "work")
    assert _run(project, "work", "--reason", "waiting") == 0
    assert _git(project, "rev-parse", "work") == tip
    assert _run(project, "work", "--reason", "now committed", "--commit", "--no-push") == 0
    assert _git(project, "rev-parse", "work") != tip
