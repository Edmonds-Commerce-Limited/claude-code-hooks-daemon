"""``branch-reject request --remote-only`` and the remote no-value delete (ledger N763)."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_reject import HOUR, _items, _reviewer
from tests.unit.core.test_branch_reject_remote import (
    PR,
    REMOTE,
    FakeGh,
    _git,
    _heads,
    _pr,
    _tip,
    origin_and_clone,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_reject_remote
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_CONCEDE,
    DispatchRecord,
    RejectRoute,
    RejectStore,
    Verdict,
    read_ledger,
)
from claude_code_hooks_daemon.core.branch_reject_remote import RemoteRemoval
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_branch_reject_digest,
    cmd_branch_reject_request,
    cmd_delete_branch,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhRunner

__all__ = ["origin_and_clone"]


@pytest.fixture
def project(origin_and_clone: tuple[Path, Path]) -> Path:
    work = origin_and_clone[1]
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    return work


@pytest.fixture
def store(project: Path) -> RejectStore:
    return RejectStore(project / BranchesConfig().reject.state_dir)


def _gh(monkeypatch: pytest.MonkeyPatch, gh: FakeGh) -> None:
    monkeypatch.setattr(branch_reject_remote, "pr_runner", lambda _repo: gh)


def _request(
    project: Path, capsys: pytest.CaptureFixture[str], **extra: Any
) -> tuple[int, str, str]:
    args = argparse.Namespace(
        project_root=project,
        branch="novel",
        format="json",
        remote_only=True,
        **{"reasons": "superseded by the merged rewrite", **extra},
    )
    code = cmd_branch_reject_request(args)
    out, err = capsys.readouterr()
    return code, out, err


def _delete(
    project: Path, capsys: pytest.CaptureFixture[str], *, dry_run: bool = False
) -> tuple[int, str, str]:
    args = argparse.Namespace(
        project_root=project,
        branches=["novel"],
        protected_ref=None,
        dry_run=dry_run,
        format="text",
        remote_only=True,
    )
    code = cmd_delete_branch(args)
    out, err = capsys.readouterr()
    return code, out, err


def _verdict_for(store: RejectStore, nonce: str) -> None:
    request = store.read_request(nonce)
    assert request is not None
    reviewer = _reviewer()
    store.write_dispatch(
        DispatchRecord(
            nonce=nonce,
            session_id=reviewer.session_id,
            tool_use_id="toolu_x",
            agent_id=reviewer.agent_id,
        )
    )
    store.write_verdict(
        Verdict(
            verdict_id=nonce,
            nonce=nonce,
            branch=request.branch,
            tip=request.tip,
            default_sha=request.default_sha,
            inventory=request.inventory,
            items=_items(request.inventory, DECISION_CONCEDE),
            overall=DECISION_CONCEDE,
            issued_at=request.created_at,
            reviewer=reviewer,
            remote=request.remote,
        )
    )


def test_the_flag_is_parsed() -> None:
    args = build_parser().parse_args(
        ["branch-reject", "request", "novel", "--remote-only", "--reasons", "why"]
    )
    assert args.remote_only is True
    assert args.reasons == "why"
    plain = build_parser().parse_args(["branch-reject", "request", "x", "--reasons", "why"])
    assert plain.remote_only is False


def test_a_request_without_reasons_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        build_parser().parse_args(["branch-reject", "request", "novel"])
    assert raised.value.code == 2
    assert "--reasons" in capsys.readouterr().err


def test_empty_reasons_are_refused_with_the_fix(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, _out, err = _request(project, capsys, reasons="  ")
    assert code == 1
    assert "--reasons" in err


def test_a_closed_pr_branch_gets_a_remote_scope_request(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    data = json.loads(out)
    assert (data["remote"], data["pr_number"], data["tip"]) == (REMOTE, PR, _tip(project))
    (entry,) = data["requests"]
    stored = store.read_request(entry["nonce"])
    assert stored is not None and stored.remote == REMOTE


def test_an_open_pr_is_named_and_the_request_is_stored(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _gh(monkeypatch, FakeGh([_pr("OPEN", oid=_tip(project))]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    assert json.loads(out)["open_prs"] == [PR]
    assert (store.root / "requests").exists()


def test_the_local_request_points_a_remote_only_branch_at_the_flag(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = argparse.Namespace(
        project_root=project, branch="novel", format="json", remote_only=False
    )
    assert cmd_branch_reject_request(args) == 1
    assert "--remote-only" in capsys.readouterr().err


_SCP_URL = "git@github.com:acme/widgets.git"


def _ssh_remote(project: Path, ssh_command: str) -> None:
    """Point the remote at an ssh URL git reaches locally, with ``core.sshCommand`` set."""
    origin = project.parent / "origin.git"
    _git(project, "remote", "set-url", REMOTE, _SCP_URL)
    _git(project, "config", f"url.{origin}.insteadOf", _SCP_URL)
    _git(project, "config", "core.sshCommand", ssh_command)


def test_the_local_request_names_the_approval_route_when_the_ssh_host_is_unjudgeable(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub #909: a route that cannot run on this repository is not advised."""
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    _ssh_remote(project, "/opt/bin/wrapper")
    args = argparse.Namespace(
        project_root=project, branch="novel", format="json", remote_only=False
    )
    assert cmd_branch_reject_request(args) == 1
    err = capsys.readouterr().err
    assert "branch-reject request novel --remote-only" not in err
    assert "core.sshCommand runs /opt/bin/wrapper, not ssh" in err
    assert "delete-branch --remote-only novel --approval" in err
    assert "--approval-team" in err


def test_the_remote_request_proceeds_with_a_deploy_key_ssh_command(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GitHub #909: ``core.sshCommand = ssh -i <key> -o IdentitiesOnly=yes`` is honoured."""
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    _ssh_remote(project, "ssh -i /k/deploy_key -o IdentitiesOnly=yes")
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    assert json.loads(out)["remote"] == REMOTE


def test_delete_without_a_verdict_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, _, _ = _delete(project, capsys)
    assert code == 1
    assert "refs/heads/novel" in _heads(project)


def test_a_no_value_verdict_unlocks_the_leased_remote_delete(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tip = _tip(project)
    _gh(monkeypatch, FakeGh([_pr(oid=tip)]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    code, out, err = _delete(project, capsys)
    assert code == 0, err
    assert "refs/heads/novel" not in _heads(project)
    assert f"git push {REMOTE} {tip}:refs/heads/novel" in out
    assert "requester's reasons: superseded by the merged rewrite" in out
    assert "bundle" not in out
    (line,) = read_ledger(project / BranchesConfig().reject.ledger_path)
    assert line.remote == REMOTE
    digest = argparse.Namespace(project_root=project, format="text", mark_read=False)
    assert cmd_branch_reject_digest(digest) == 0
    shown = capsys.readouterr().out
    assert f"REMOVED {REMOTE}/novel (remote)" in shown
    assert "STILL PRESENT" not in shown


def test_a_dry_run_reports_a_no_value_verdict_delete_and_deletes_nothing(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tip = _tip(project)
    _gh(monkeypatch, FakeGh([_pr(oid=tip)]))
    code, out, err = _request(project, capsys)
    assert code == 0, err
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    code, out, err = _delete(project, capsys, dry_run=True)
    assert code == 0, err
    assert f"Would delete {REMOTE}/novel at {tip[:12]} (no-value verdict)" in out
    assert "refs/heads/novel" in _heads(project)
    assert not read_ledger(project / BranchesConfig().reject.ledger_path)


def test_a_dry_run_without_a_verdict_refuses_the_branch(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, out, err = _delete(project, capsys, dry_run=True)
    assert code == 1
    assert "Would delete" not in out
    assert f"Refused {REMOTE}/novel" in err
    assert "refs/heads/novel" in _heads(project)


def test_a_tip_moved_after_the_verdict_is_refused_by_the_cli(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, out, _ = _request(project, capsys)
    assert code == 0
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    _git(project, "checkout", "-q", "-b", "novel", f"{REMOTE}/novel")
    _git(project, "commit", "-q", "--allow-empty", "-m", "after the verdict")
    _git(project, "push", "-q", REMOTE, "novel")
    _git(project, "checkout", "-q", "main")
    _git(project, "branch", "-q", "-D", "novel")
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, _, _ = _delete(project, capsys)
    assert code == 1
    assert _tip(project) in _heads(project)


def test_an_expired_verdict_is_refused_by_the_cli(
    project: Path,
    store: RejectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _gh(monkeypatch, FakeGh([_pr(oid=_tip(project))]))
    code, out, _ = _request(project, capsys)
    assert code == 0
    (entry,) = json.loads(out)["requests"]
    _verdict_for(store, entry["nonce"])
    lifetime = BranchesConfig().reject.verdict_lifetime_hours * HOUR
    real = branch_reject_remote.delete_rejected_remote

    def later(
        repo: Path,
        branches: BranchesConfig,
        default: str,
        name: str,
        route: RejectRoute,
        runner: GhRunner,
    ) -> RemoteRemoval:
        moved = replace(route, now=route.now + lifetime + HOUR)
        return real(repo, branches, default, name, moved, runner)

    monkeypatch.setattr(branch_reject_remote, "delete_rejected_remote", later)
    code, _, err = _delete(project, capsys)
    assert code == 1
    assert "expired" in err
    assert "refs/heads/novel" in _heads(project)
