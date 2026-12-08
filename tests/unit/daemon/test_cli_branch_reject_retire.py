"""Plan 00637: the coordinator retire through the CLI, and ``branch-reject report``."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_reject_remote import (
    REMOTE,
    FakeGh,
    _heads,
    _tip,
    origin_and_clone,
    review_threads,
)
from tests.unit.daemon.test_cli_branch_reject_remote import _verdict_for

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_reject_remote
from claude_code_hooks_daemon.core.branch_reject import RejectStore, read_ledger
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_branch_reject_report,
    cmd_branch_reject_request,
    cmd_delete_branch,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    TeamSeat,
)

__all__ = ["origin_and_clone"]

COORDINATOR = SeatContext(
    SeatState.RESOLVED,
    ProbeReason.RESOLVED,
    seats=(TeamSeat("alpha", RoleKind.DECLARED, "coordinator"),),
)
WORKER = SeatContext(
    SeatState.RESOLVED,
    ProbeReason.RESOLVED,
    seats=(TeamSeat("alpha", RoleKind.DECLARED, "worker"),),
)


@pytest.fixture
def project(origin_and_clone: tuple[Path, Path]) -> Path:
    work = origin_and_clone[1]
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    return work


@pytest.fixture
def store(project: Path) -> RejectStore:
    return RejectStore(project / BranchesConfig().reject.state_dir)


def _seat(monkeypatch: pytest.MonkeyPatch, context: SeatContext) -> list[Mapping[str, str]]:
    seen: list[Mapping[str, str]] = []

    def probe(environ: Mapping[str, str], *, detection_enabled: bool) -> SeatContext:
        seen.append(environ)
        return context

    monkeypatch.setattr(branch_reject_remote, "probe_seat", probe)
    return seen


def _gh(monkeypatch: pytest.MonkeyPatch, gh: FakeGh) -> None:
    monkeypatch.setattr(branch_reject_remote, "pr_runner", lambda _repo: gh)


def _request(project: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    args = argparse.Namespace(
        project_root=project,
        branch="novel",
        format="json",
        remote_only=True,
        reasons="superseded by the merged rewrite",
    )
    code = cmd_branch_reject_request(args)
    out, err = capsys.readouterr()
    return code, out, err


def _delete(project: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    args = argparse.Namespace(
        project_root=project,
        branches=["novel"],
        protected_ref=None,
        dry_run=False,
        format="text",
        remote_only=True,
    )
    code = cmd_delete_branch(args)
    out, err = capsys.readouterr()
    return code, out, err


def _report(
    project: Path, capsys: pytest.CaptureFixture[str], **extra: Any
) -> tuple[int, str, str]:
    values: dict[str, Any] = {"project_root": project, "hours": 24, "format": "text"}
    values.update(extra)
    code = cmd_branch_reject_report(argparse.Namespace(**values))
    out, err = capsys.readouterr()
    return code, out, err


def test_the_report_command_is_parsed() -> None:
    args = build_parser().parse_args(["branch-reject", "report"])
    assert (args.hours, args.format) == (24, "text")
    args = build_parser().parse_args(["branch-reject", "report", "--hours", "48"])
    assert args.hours == 48


def test_a_coordinator_retires_a_no_pr_branch_end_to_end(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tip = _tip(project)
    seen = _seat(monkeypatch, COORDINATOR)
    _gh(monkeypatch, FakeGh([]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    data = json.loads(out)
    assert (data["pr_number"], data["coordinator_retire"]) == (None, True)
    (entry,) = data["requests"]
    _verdict_for(store, entry["nonce"])
    code, out, err = _delete(project, capsys)
    assert code == 0, err
    assert "refs/heads/novel" not in _heads(project)
    assert "coordinator retire" in out
    assert f"git push {REMOTE} {tip}:refs/heads/novel" in out
    assert len(seen) == 2, "the seat is probed at request AND at delete time"
    (line,) = read_ledger(project / BranchesConfig().reject.ledger_path)
    assert line.remote == REMOTE
    code, out, _ = _report(project, capsys)
    assert code == 0
    assert f"RETIRED {REMOTE}/novel at {tip[:12]}" in out
    assert entry["nonce"] in out
    code, out, _ = _report(project, capsys, format="json")
    (listed,) = json.loads(out)["retired"]
    assert (listed["branch"], listed["remote"], listed["tip"]) == ("novel", REMOTE, tip)


@pytest.mark.parametrize(
    "context",
    [WORKER, SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL)],
    ids=["worker", "absent"],
)
def test_any_other_seat_is_refused_a_no_pr_branch(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    context: SeatContext,
) -> None:
    _seat(monkeypatch, context)
    _gh(monkeypatch, FakeGh([]))
    code, _, err = _request(project, capsys)
    assert code == 1
    assert "coordinator" in err
    assert not (store.root / "requests").exists()


def test_a_verdict_requested_as_coordinator_is_refused_to_a_worker(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seat(monkeypatch, COORDINATOR)
    _gh(monkeypatch, FakeGh([]))
    code, out, _ = _request(project, capsys)
    assert code == 0
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    _seat(monkeypatch, WORKER)
    code, _, err = _delete(project, capsys)
    assert code == 1
    assert "coordinator" in err
    assert "refs/heads/novel" in _heads(project)


def test_an_open_review_comment_at_delete_time_is_refused(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seat(monkeypatch, COORDINATOR)
    stale = {"number": 17, "state": "CLOSED", "headRefName": "novel"}
    pr = {**stale, "headRefOid": "b" * 40, "isCrossRepository": False}
    _gh(monkeypatch, FakeGh([pr]))
    code, out, _ = _request(project, capsys)
    assert code == 0
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    _gh(monkeypatch, FakeGh([pr], threads={17: review_threads(False)}))
    code, _, err = _delete(project, capsys)
    assert code == 1
    assert "open review comment" in err
    assert "refs/heads/novel" in _heads(project)


def test_an_empty_report_says_so(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _report(project, capsys)
    assert code == 0
    assert "No remote branch retired in the last 24 hour(s)." in out


def test_a_damaged_ledger_fails_the_report(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = project / BranchesConfig().reject.ledger_path
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("not json\n", encoding="utf-8")
    code, _, err = _report(project, capsys)
    assert code == 2
    assert "cannot be read" in err
