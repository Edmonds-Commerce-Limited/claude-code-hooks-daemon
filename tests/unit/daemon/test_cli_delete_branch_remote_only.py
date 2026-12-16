"""``delete-branch --remote-only``: the leased agent route to a proven remote delete."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout, run_git

from claude_code_hooks_daemon.core.branch_delete_exec import PushFailureKind, PushRefusal
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_delete_branch

_EXIT_REFUSED = 1
_EXIT_USAGE = 2


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`dup` is merged into main (an ancestor of it); `novel` is not and holds a file found nowhere else."""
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
    for name in ("dup", "novel"):
        run_git(work, "checkout", "-q", "-b", name, "main")
        (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        run_git(work, "add", f"{name}.txt")
        run_git(work, "commit", "-m", name)
        run_git(work, "push", "-u", "origin", name)
        run_git(work, "checkout", "-q", "main")
    run_git(work, "merge", "--no-ff", "-m", "merge dup", "dup")
    run_git(work, "push", "origin", "main")
    run_git(work, "fetch", "origin")
    return work


def _heads(work: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(work), "ls-remote", "--heads", "origin"],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout


def _args(repo: Path, branches: list[str], **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "branches": branches,
        "protected_ref": None,
        "dry_run": False,
        "format": "text",
        "remote_only": True,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def test_the_flag_is_parsed() -> None:
    args = build_parser().parse_args(["delete-branch", "--remote-only", "dup"])
    assert args.remote_only is True


def test_a_proven_branch_is_deleted_and_its_restore_line_printed(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dup`` is an ancestor of the default, so the remote copy goes."""
    assert cmd_delete_branch(_args(clone, ["dup"])) == 0
    out = capsys.readouterr().out
    assert "Deleted remote branch(es): origin/dup" in out
    assert "refs/heads/dup" not in _heads(clone)


def test_an_unproven_branch_is_refused_with_exit_one(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_args(clone, ["novel"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    assert "origin/novel" in captured.out + captured.err
    assert "refs/heads/novel" in _heads(clone)


def test_a_batch_refusal_names_the_holder_in_the_same_run(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """backup-2 carries backup-1's work as a cherry-pick, so the pair is refused together (#779)."""
    run_git(clone, "checkout", "-q", "-b", "backup-1", "main")
    (clone / "x.txt").write_text("x\n", encoding="utf-8")
    run_git(clone, "add", "x.txt")
    run_git(clone, "commit", "-m", "x")
    run_git(clone, "push", "-u", "origin", "backup-1")
    run_git(clone, "checkout", "-q", "-b", "backup-2", "main")
    (clone / "y.txt").write_text("y\n", encoding="utf-8")
    run_git(clone, "add", "y.txt")
    run_git(clone, "commit", "-m", "y")
    run_git(clone, "cherry-pick", "main..backup-1")
    run_git(clone, "push", "-u", "origin", "backup-2")
    run_git(clone, "checkout", "-q", "main")
    run_git(clone, "fetch", "origin")
    assert cmd_delete_branch(_args(clone, ["backup-1", "backup-2"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "delete backup-1 on its own and keep backup-2" in text
    assert "refs/heads/backup-1" in _heads(clone)
    capsys.readouterr()
    assert cmd_delete_branch(_args(clone, ["backup-1"])) == 0
    assert "refs/heads/backup-1" not in _heads(clone)


def test_protected_ref_has_no_meaning_here_and_is_a_usage_error(clone: Path) -> None:
    assert cmd_delete_branch(_args(clone, ["dup"], protected_ref="main")) == _EXIT_USAGE
    assert "refs/heads/dup" in _heads(clone)


def test_dry_run_prints_each_verdict_and_deletes_nothing(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_delete_branch(_args(clone, ["dup", "novel"], dry_run=True))
    captured = capsys.readouterr()
    assert code == _EXIT_REFUSED
    assert "Would delete origin/dup" in captured.out
    assert "origin/novel" in captured.err
    heads = _heads(clone)
    assert "refs/heads/dup" in heads
    assert "refs/heads/novel" in heads


def test_dry_run_of_only_proven_branches_exits_zero(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_args(clone, ["dup"], dry_run=True)) == 0
    assert "Would delete origin/dup" in capsys.readouterr().out
    assert "refs/heads/dup" in _heads(clone)


def _reject_every_push(clone: Path) -> None:
    """A pre-receive hook on the origin makes a proven delete fail at the push."""
    hook = clone.parent / "origin.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho no >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)


def test_the_voted_route_paragraph_is_printed_for_a_name_the_proof_refused(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_args(clone, ["novel"])) == _EXIT_REFUSED
    assert "voted route" in capsys.readouterr().err


def test_a_failed_push_of_a_proven_name_does_not_print_the_voted_route(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _reject_every_push(clone)
    assert cmd_delete_branch(_args(clone, ["dup"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    assert "origin/dup" in captured.out + captured.err
    assert "voted route" not in captured.err
    assert "refs/heads/dup" in _heads(clone)


def test_a_proof_refusal_beside_a_failed_push_still_prints_the_voted_route(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _reject_every_push(clone)
    assert cmd_delete_branch(_args(clone, ["novel", "dup"])) == _EXIT_REFUSED
    assert "voted route" in capsys.readouterr().err


def test_a_voted_route_name_whose_push_fails_on_auth_gets_no_voted_route_paragraph(
    clone: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route accepted the name; only git's credential was missing."""
    auth = PushRefusal("origin/novel: authentication failed", PushFailureKind.AUTHENTICATION)
    monkeypatch.setattr(cli, "_has_remote_verdict", lambda *a, **k: True)
    monkeypatch.setattr(cli, "_delete_rejected_remotes", lambda *a, **k: ({}, [auth]))
    assert cmd_delete_branch(_args(clone, ["novel"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    assert "origin/novel: authentication failed" in captured.err
    assert "voted route" not in captured.err


def test_a_voted_route_refusal_that_is_not_a_push_failure_keeps_the_paragraph(
    clone: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_has_remote_verdict", lambda *a, **k: True)
    monkeypatch.setattr(
        cli, "_delete_rejected_remotes", lambda *a, **k: ({}, ["origin/novel: no vote"])
    )
    assert cmd_delete_branch(_args(clone, ["novel"])) == _EXIT_REFUSED
    assert "voted route" in capsys.readouterr().err


def test_a_rejected_remote_push_failure_is_typed(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``_delete_rejected_remotes`` turns the route's push failure into a PushRefusal."""
    from claude_code_hooks_daemon.core import branch_reject_remote
    from claude_code_hooks_daemon.core.branch_reject_remote import RejectPushFailedError

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RejectPushFailedError("origin/novel: authentication failed; ledger records it")

    route: Any = object()
    monkeypatch.setattr(branch_reject_remote, "delete_rejected_remote", fail)
    monkeypatch.setattr(branch_reject_remote, "pr_runner", lambda repo: None)
    removed, refused = cli._delete_rejected_remotes(
        clone, cli._branches_config(clone), "main", ["novel"], (route, "")
    )
    assert removed == {}
    assert isinstance(refused[0], PushRefusal)


def test_a_refused_name_does_not_stop_a_proven_one_and_exit_is_nonzero(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_delete_branch(_args(clone, ["novel", "dup"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    assert "Deleted remote branch(es): origin/dup" in captured.out
    assert "origin/novel" in captured.out + captured.err
    heads = _heads(clone)
    assert "refs/heads/dup" not in heads
    assert "refs/heads/novel" in heads
