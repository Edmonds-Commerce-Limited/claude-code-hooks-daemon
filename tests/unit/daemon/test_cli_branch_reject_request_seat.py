"""The seat rule of branch-reject request (Plan 00665 A7, owner ruling O5)."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
from tests.unit.core.test_branch_reject import _git, config, repo

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    TeamSeat,
)

__all__ = ["config", "repo"]


class _Resolver:
    def __init__(self, seat: SeatContext) -> None:
        self.seat = seat

    def resolve(self, signals: object) -> SeatContext:
        return self.seat


def _as(monkeypatch: pytest.MonkeyPatch, seat: SeatContext, session: str = "s1") -> None:
    monkeypatch.setattr(cli, "_requester_seat_resolver", lambda repo: _Resolver(seat))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)


def _holding(role: str) -> SeatContext:
    return SeatContext(
        SeatState.RESOLVED, ProbeReason.RESOLVED, (TeamSeat("t", RoleKind.DECLARED, role),)
    )


def _request(repo: Path) -> argparse.Namespace:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    return argparse.Namespace(
        project_root=repo, branch="feat", format="json", reasons="superseded by the rewrite"
    )


def test_a_worker_may_request_a_branch_its_seat_created(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(repo, "config", f"branch.feat.{CREATOR_KEY}", "s1:a1")
    _as(monkeypatch, _holding("worker"))
    assert cli.cmd_branch_reject_request(_request(repo)) == 0


def test_a_worker_is_refused_a_branch_another_seat_created(
    repo: Path,
    config: BranchRejectConfig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _git(repo, "config", f"branch.feat.{CREATOR_KEY}", "other:a1")
    _as(monkeypatch, _holding("worker"))
    assert cli.cmd_branch_reject_request(_request(repo)) == 1
    assert "worker seat may request" in capsys.readouterr().err
    assert not (repo / config.state_dir / "requests").exists()


def test_a_worker_remote_only_request_needs_its_own_creator_record(
    repo: Path,
    config: BranchRejectConfig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _as(monkeypatch, _holding("worker"), session="teammate")
    args = _request(repo)
    args.remote_only = True
    assert cli.cmd_branch_reject_request(args) == 1
    assert "worker seat may request" in capsys.readouterr().err
    assert not (repo / config.state_dir / "requests").exists()


def test_the_coordinator_may_request_any_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(repo, "config", f"branch.feat.{CREATOR_KEY}", "other:a1")
    _as(monkeypatch, _holding("coordinator"))
    assert cli.cmd_branch_reject_request(_request(repo)) == 0


def test_a_seat_probe_timeout_says_retry_never_not_a_coordinator(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _as(monkeypatch, SeatContext.unresolved(ProbeReason.COMMAND_TIMEOUT))
    assert cli.cmd_branch_reject_request(_request(repo)) == 1
    err = capsys.readouterr().err
    assert "could not determine the seat, retry" in err
    assert "coordinator" not in err


def test_an_invalid_team_seat_block_says_retry(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(repo: Path) -> _Resolver:
        raise ValueError("invalid team_seat block")

    monkeypatch.setattr(cli, "_requester_seat_resolver", broken)
    assert cli.cmd_branch_reject_request(_request(repo)) == 1
    assert "could not determine the seat, retry" in capsys.readouterr().err


def test_no_team_leaves_the_request_open_to_any_session(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as(monkeypatch, SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL))
    assert cli.cmd_branch_reject_request(_request(repo)) == 0
