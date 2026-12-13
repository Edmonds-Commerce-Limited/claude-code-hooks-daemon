"""A verified human approval deletes one unmerged published remote branch (Plan 00665 A6, O4).

Every clause of the owner's ruling has its own test: the approver is a declared human
verified on the bus; one remote, one branch and one full tip; used once; leased on that
tip; no ref created; and refused unless another remote branch already holds the tip.
The bus is behind the ``verify`` seam, so no test needs a live one.
"""

import hashlib
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_approved_delete as approved
from claude_code_hooks_daemon.core.branch_approved_delete import (
    ApprovalRefusedError,
    approval_ledger,
    approval_statement,
    bus_verifier,
    delete_approved_unmerged,
    statement_digest,
)
from claude_code_hooks_daemon.utils.human_approval import (
    ApprovalCite,
    Refusal,
    VerifiedLine,
    VerifyFailure,
)
from claude_code_hooks_daemon.utils.teamchat_seat import SessionSignals
from tests.support.git_fixtures import git_setup_timeout, run_git

EVENT_ID = "$" + "A" * 43
OTHER_EVENT_ID = "$" + "B" * 43
CITE = ApprovalCite("team-a", EVENT_ID)
SIGNALS = SessionSignals("rt", "kit")


def _out(work: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _heads(work: Path) -> str:
    return _out(work, "ls-remote", "--heads", "origin")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`pub` is unmerged and published; `keeper` (a later commit on `pub`) also holds its tip."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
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


@pytest.fixture
def tip(clone: Path) -> str:
    return _out(clone, "rev-parse", "origin/pub")


def _accept(cite: ApprovalCite, digest: str) -> str | None:
    return None


def _run(
    clone: Path,
    tip: str,
    *,
    name: str = "pub",
    verify: Callable[[ApprovalCite, str], str | None] = _accept,
    ledger_dir: Path | None = None,
    config: BranchesConfig | None = None,
) -> approved.ApprovedRemoval:
    return delete_approved_unmerged(
        clone,
        config or BranchesConfig(),
        "main",
        name,
        tip=tip,
        cite=CITE,
        verify=verify,
        ledger=approval_ledger(ledger_dir or clone / ".approvals"),
    )


def _bus_line(room: str = "questions", human: bool = True, event: str = EVENT_ID) -> VerifiedLine:
    return VerifiedLine("team-a", event, room, human, "", 1, body_sha256="")


def _digest(tip: str, remote: str = "origin", name: str = "pub") -> str:
    return statement_digest(approval_statement(remote, name, tip))


def _push_late_commit(clone: Path) -> None:
    run_git(clone, "checkout", "-q", "pub")
    (clone / "late.txt").write_text("late\n", encoding="utf-8")
    run_git(clone, "add", "late.txt")
    run_git(clone, "commit", "-m", "late")
    run_git(clone, "push", "origin", "pub")
    run_git(clone, "checkout", "-q", "main")


def test_a_verified_approval_deletes_the_unmerged_branch_at_its_tip(clone: Path, tip: str) -> None:
    removal = _run(clone, tip)
    assert (removal.remote, removal.name, removal.tip) == ("origin", "pub", tip)
    assert removal.holder == "keeper"
    assert "refs/heads/pub" not in _heads(clone)
    assert "refs/heads/keeper" in _heads(clone)


def test_the_statement_names_remote_branch_and_full_tip(tip: str) -> None:
    assert approval_statement("origin", "pub", tip) == f"approve-delete origin pub {tip}"
    assert statement_digest("x") == hashlib.sha256(b"x").hexdigest()


def test_the_verifier_is_asked_about_this_remote_branch_and_tip(clone: Path, tip: str) -> None:
    seen: list[str] = []

    def verify(cite: ApprovalCite, digest: str) -> str | None:
        seen.append(digest)
        return None

    _run(clone, tip, verify=verify)
    assert seen == [_digest(tip)]


def test_an_unverified_approval_deletes_nothing(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="not a declared human"):
        _run(clone, tip, verify=lambda cite, digest: "not a declared human")
    assert "refs/heads/pub" in _heads(clone)


def test_a_short_sha_does_not_match(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="40"):
        _run(clone, tip[:12])
    assert "refs/heads/pub" in _heads(clone)


def test_a_sha_that_is_not_the_branch_tip_does_not_match(clone: Path, tip: str) -> None:
    keeper_tip = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, keeper_tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_different_remote_does_not_match(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError):
        _run(clone, tip, config=BranchesConfig(remote="elsewhere"))
    assert "refs/heads/pub" in _heads(clone)


def test_a_line_naming_another_remote_fails_the_bus_check(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "questions", True, "", 1, _digest(tip, "elsewhere"))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_a_line_naming_another_branch_fails_the_bus_check(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "questions", True, "", 1, _digest(tip, name="other"))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_a_line_naming_a_short_sha_fails_the_bus_check(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "questions", True, "", 1, _digest(tip[:12]))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_an_approval_is_used_once(clone: Path, tip: str) -> None:
    _run(clone, tip)
    run_git(clone, "push", "origin", f"{tip}:refs/heads/pub")
    with pytest.raises(ApprovalRefusedError, match="already used"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_the_consumption_is_recorded_durably(clone: Path, tip: str, tmp_path: Path) -> None:
    ledger_dir = tmp_path / "state"
    _run(clone, tip, ledger_dir=ledger_dir)
    recorded = ledger_dir / approved.LEDGER_FILE_NAME
    assert recorded.is_file()
    assert EVENT_ID in recorded.read_text(encoding="utf-8")


def test_a_moved_tip_lapses_the_approval_under_the_lease(
    clone: Path, tip: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = approved.live_remote_listing

    def listing_then_move(
        directory: Path, remote: str, names: list[str]
    ) -> tuple[dict[str, str], list[str]]:
        result = real(directory, remote, names)
        _push_late_commit(clone)
        return result

    monkeypatch.setattr(approved, "live_remote_listing", listing_then_move)
    with pytest.raises(ApprovalRefusedError, match="refused"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_tip_that_already_moved_is_refused(clone: Path, tip: str) -> None:
    _push_late_commit(clone)
    run_git(clone, "fetch", "origin")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_the_delete_creates_no_ref(clone: Path, tip: str) -> None:
    before = set(_out(clone, "for-each-ref", "--format=%(refname)").splitlines())
    _run(clone, tip)
    after = set(_out(clone, "for-each-ref", "--format=%(refname)").splitlines())
    assert after <= before
    assert _out(clone, "tag", "--list") == ""


def test_a_branch_no_other_ref_holds_is_refused(clone: Path, tip: str) -> None:
    run_git(clone, "push", "origin", "--delete", "keeper")
    run_git(clone, "fetch", "--prune", "origin")
    with pytest.raises(ApprovalRefusedError, match="holds its tip"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_tag_never_counts_as_the_holder(clone: Path, tip: str) -> None:
    run_git(clone, "push", "origin", "--delete", "keeper")
    run_git(clone, "fetch", "--prune", "origin")
    run_git(clone, "tag", "kept", tip)
    run_git(clone, "push", "origin", "kept")
    with pytest.raises(ApprovalRefusedError, match="holds its tip"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_holder_that_moved_on_the_remote_is_refused(clone: Path, tip: str) -> None:
    """The tracking ref says `keeper` holds the tip; the live remote no longer agrees."""
    origin = _out(clone, "remote", "get-url", "origin")
    main_sha = _out(clone, "rev-parse", "origin/main")
    run_git(clone, "--git-dir", origin, "update-ref", "refs/heads/keeper", main_sha)
    with pytest.raises(ApprovalRefusedError, match="keeper"):
        _run(clone, tip)
    assert "refs/heads/pub" in _heads(clone)


def test_the_default_branch_is_never_deleted(clone: Path) -> None:
    main_tip = _out(clone, "rev-parse", "origin/main")
    with pytest.raises(ApprovalRefusedError, match="default"):
        _run(clone, main_tip, name="main")
    assert "refs/heads/main" in _heads(clone)


def test_bus_verifier_accepts_a_declared_humans_line_naming_the_statement(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "questions", True, "", 1, _digest(tip))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is None


def test_bus_verifier_refuses_a_line_that_is_not_a_declared_human(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "questions", False, "", 1, _digest(tip))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_bus_verifier_refuses_a_line_outside_the_questions_room(tip: str) -> None:
    line = VerifiedLine("team-a", EVENT_ID, "general", True, "", 1, _digest(tip))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_bus_verifier_refuses_a_line_about_another_event(tip: str) -> None:
    line = VerifiedLine("team-a", OTHER_EVENT_ID, "questions", True, "", 1, _digest(tip))
    verify = bus_verifier(SIGNALS, lambda signals, cite: line)
    assert verify(CITE, _digest(tip)) is not None


def test_bus_verifier_relays_the_bus_refusal(tip: str) -> None:
    verify = bus_verifier(SIGNALS, lambda signals, cite: VerifyFailure(Refusal.NOT_HUMAN))
    reason = verify(CITE, _digest(tip))
    assert reason is not None
    assert "declared human" in reason


def test_bus_verifier_refuses_a_line_with_no_body_hash(tip: str) -> None:
    verify = bus_verifier(SIGNALS, lambda signals, cite: _bus_line())
    assert verify(CITE, _digest(tip)) is not None
