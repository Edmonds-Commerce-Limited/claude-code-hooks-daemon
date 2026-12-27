"""A vote on the uncommitted changes of a done worktree lets the whole reap remove it (#1199)."""

import argparse
import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    write,
    write_config,
)
from tests.unit.core.test_branch_reject import _items, _reviewer

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_REMOVE,
    VOTE_DECIDE,
    DispatchRecord,
    RejectRequest,
    RejectStore,
    Verdict,
    read_ledger,
)
from claude_code_hooks_daemon.core.branch_reject_markers import REVIEWER_AGENT_TYPE
from claude_code_hooks_daemon.core.branch_removal_request import VotedChanges
from claude_code_hooks_daemon.core.whole_worktree_reap import WholeReap
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_reject_request

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

SUBJECT = f"worktree:{NAME}"
REASONS = "saved elsewhere and judged worthless"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    made = make_repo(tmp_path)
    write_config(made, 'version: "2.0"\n')
    (made / ".claude" / "hooks-daemon").mkdir()
    return made


@pytest.fixture
def worktree(repo: Path) -> Path:
    """A done, detached worktree with a changed, a deleted and an untracked file."""
    path = add_done_worktree(repo)
    git(path, "checkout", "--quiet", "--detach")
    write(path / "work.txt", "changed\n")
    (path / ".gitignore").unlink()
    write(path / "note.txt", "a note\n")
    return path


@pytest.fixture
def store(repo: Path) -> RejectStore:
    return RejectStore(repo / BranchesConfig().reject.state_dir)


def _ask(repo: Path, name: str = NAME) -> int:
    return cmd_branch_reject_request(
        argparse.Namespace(
            project_root=repo, branch=name, worktree=True, format="json", reasons=REASONS
        )
    )


def _asked(repo: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]) -> RejectRequest:
    code = _ask(repo)
    out, err = capsys.readouterr()
    assert code == 0, err
    (entry,) = json.loads(out)["requests"]
    request = store.read_request(entry["nonce"])
    assert request is not None
    return request


def _answer(store: RejectStore, request: RejectRequest, decision: str = "concede") -> None:
    """The dispatch and the verdict of the defender, as its stop records them."""
    reviewer = _reviewer()
    store.write_dispatch(
        DispatchRecord(
            nonce=request.nonce,
            session_id=reviewer.session_id,
            tool_use_id="toolu_x",
            agent_id=reviewer.agent_id,
        )
    )
    store.write_verdict(
        Verdict(
            verdict_id=request.nonce,
            nonce=request.nonce,
            branch=request.branch,
            tip=request.tip,
            default_sha=request.default_sha,
            inventory=request.inventory,
            items=_items(request.inventory, decision),
            overall=decision,
            issued_at=time.time(),
            reviewer=reviewer,
        )
    )


def test_the_request_shows_the_voter_every_change(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _ask(repo) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["branch"] == SUBJECT
    assert shown["reviewer_type"] == REVIEWER_AGENT_TYPE
    prompt = shown["requests"][0]["prompt"]
    assert f"worktree `{NAME}`" in prompt
    assert "- note.txt" in prompt and "- work.txt" in prompt
    assert "the worktree is deleted" in prompt
    assert "branch is deleted" not in prompt
    assert git(repo, "show", f"{shown['tip']}:note.txt") == "a note\n"


def test_the_text_form_names_the_next_step(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_branch_reject_request(
        argparse.Namespace(
            project_root=repo, branch=NAME, worktree=True, format="text", reasons=REASONS
        )
    )
    out = capsys.readouterr().out
    assert code == 0
    assert f"worktree-reap --reap --whole --only {NAME}" in out
    assert "Then run delete-branch" not in out


def test_a_worktree_with_a_conceded_vote_goes(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    request = _asked(repo, store, capsys)
    _answer(store, request)

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("REAPED"), out
    assert "judged no value" in line_for(out)
    assert not worktree.exists()
    (line,) = read_ledger(repo / BranchesConfig().reject.ledger_path)
    assert (line.branch, line.tip, line.reasons) == (SUBJECT, request.tip, REASONS)


def _edited(path: Path) -> None:
    write(path / "work.txt", "changed later\n")


def _added(path: Path) -> None:
    write(path / "late.txt", "late\n")


def _staged(path: Path) -> None:
    git(path, "add", "note.txt")


@pytest.mark.parametrize("change", [_edited, _added, _staged])
def test_any_change_after_the_vote_keeps_it(
    repo: Path,
    worktree: Path,
    store: RejectStore,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[Path], None],
) -> None:
    _answer(store, _asked(repo, store, capsys))
    change(worktree)

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert worktree.is_dir()
    assert not (repo / BranchesConfig().reject.ledger_path).exists()


def test_a_change_during_the_removal_keeps_it(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(store, _asked(repo, store, capsys))

    run_reap(repo, before_reread=_edited)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert (worktree / "work.txt").read_text() == "changed later\n"


def test_without_a_vote_it_is_kept_and_the_vote_is_named(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_reap(repo)
    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert "uncommitted change" in line_for(out)
    assert f"branch-reject request --worktree {NAME}" in line_for(out)
    assert worktree.is_dir()


def test_without_a_vote_its_changes_are_not_read_into_git(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every sweep judges every worktree: one that nobody asked about must cost nothing."""
    before = git(repo, "count-objects")
    run_reap(repo)
    assert line_for(capsys.readouterr().out).startswith("KEEP")
    assert git(repo, "count-objects") == before


def test_a_vote_to_keep_keeps_it(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(store, _asked(repo, store, capsys), "keep")
    run_reap(repo)
    assert line_for(capsys.readouterr().out).startswith("KEEP")
    assert worktree.is_dir()


def test_the_decider_can_let_it_go_after_a_keep(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _asked(repo, store, capsys)
    _answer(store, first, "keep")
    second = _asked(repo, store, capsys)
    assert (second.vote, second.tip, second.answers) == (VOTE_DECIDE, first.tip, first.nonce)
    reviewer = _reviewer("decider1")
    store.write_dispatch(
        DispatchRecord(
            nonce=second.nonce,
            session_id=reviewer.session_id,
            tool_use_id="toolu_y",
            agent_id=reviewer.agent_id,
        )
    )
    store.write_verdict(
        Verdict(
            verdict_id=second.nonce,
            nonce=second.nonce,
            branch=second.branch,
            tip=second.tip,
            default_sha=second.default_sha,
            inventory=second.inventory,
            items=(),
            overall=DECISION_REMOVE,
            issued_at=time.time(),
            reviewer=reviewer,
            vote=VOTE_DECIDE,
            reason="nothing in it is wanted",
        )
    )

    assert _ask(repo) == 1
    again = capsys.readouterr().err
    assert "delete-branch" not in again
    assert "worktree-reap --reap --whole" in again

    run_reap(repo)
    assert line_for(capsys.readouterr().out).startswith("REAPED")
    assert not worktree.exists()


def test_the_other_checks_still_keep_it(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(store, _asked(repo, store, capsys))
    git(repo, "worktree", "lock", str(worktree))
    run_reap(repo)
    assert line_for(capsys.readouterr().out).startswith("KEEP")
    git(repo, "worktree", "unlock", str(worktree))
    run_reap(repo, process_cwds={1: Path("/x"), 4242: worktree})
    assert line_for(capsys.readouterr().out).startswith("KEEP")
    assert worktree.is_dir()


def test_its_own_unmerged_commit_still_keeps_it(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    git(worktree, "add", "note.txt")
    git(worktree, "commit", "-m", "Only here")
    _answer(store, _asked(repo, store, capsys))
    run_reap(repo)
    assert "not an ancestor of origin/main" in line_for(capsys.readouterr().out)
    assert worktree.is_dir()


def test_a_dry_run_uses_no_vote_up(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(store, _asked(repo, store, capsys))
    run_reap(repo, reap=False)
    assert line_for(capsys.readouterr().out).startswith("WOULD REAP")
    assert worktree.is_dir()
    assert not (repo / BranchesConfig().reject.ledger_path).exists()
    run_reap(repo)
    assert not worktree.exists()


@pytest.mark.parametrize("name", ["absent", "../x"])
def test_an_unknown_worktree_is_refused(
    repo: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _ask(repo, name) == 1
    assert capsys.readouterr().err.startswith("REFUSED")


def test_a_clean_worktree_needs_no_vote(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_done_worktree(repo)
    assert _ask(repo) == 1
    assert "no uncommitted change" in capsys.readouterr().err


def test_the_option_is_there() -> None:
    args = build_parser().parse_args(
        ["branch-reject", "request", "--worktree", NAME, "--reasons", "x"]
    )
    assert (args.worktree, args.branch) == (True, NAME)


@pytest.mark.parametrize("change", [_edited, _added])
def test_a_change_in_the_last_moment_keeps_it(
    repo: Path,
    worktree: Path,
    store: RejectStore,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Path], None],
) -> None:
    _answer(store, _asked(repo, store, capsys))
    used = VotedChanges.use

    def use_then_change(self: VotedChanges) -> None:
        used(self)
        change(worktree)

    monkeypatch.setattr(VotedChanges, "use", use_then_change)
    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    late = "work.txt" if change is _edited else "late.txt"
    assert (worktree / late).read_text() in ("changed later\n", "late\n")


def _late_at_the_removal(
    monkeypatch: pytest.MonkeyPatch, worktree: Path, change: Callable[[Path], None]
) -> None:
    drop = WholeReap._drop_worktree

    def change_then_drop(self: WholeReap, path: Path) -> str | None:
        change(worktree)
        return drop(self, path)

    monkeypatch.setattr(WholeReap, "_drop_worktree", change_then_drop)


@pytest.mark.parametrize("change", [_edited, _added])
def test_git_itself_refuses_what_came_after_the_changes_went(
    repo: Path,
    worktree: Path,
    store: RejectStore,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Path], None],
) -> None:
    _answer(store, _asked(repo, store, capsys))
    _late_at_the_removal(monkeypatch, worktree, change)

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert "modified or untracked" in line_for(out)
    late = "work.txt" if change is _edited else "late.txt"
    assert (worktree / late).read_text() in ("changed later\n", "late\n")


def test_a_file_hidden_by_an_uncommitted_rule_is_shown_and_counted(
    repo: Path, worktree: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    write(worktree / ".gitignore", "untracked/\nhidden/\n")
    (worktree / "hidden").mkdir()
    write(worktree / "hidden" / "real.txt", "real\n")
    request = _asked(repo, store, capsys)
    assert "hidden/real.txt" in request.inventory.paths
    _answer(store, request)

    write(worktree / "hidden" / "late.txt", "late\n")
    run_reap(repo)
    assert line_for(capsys.readouterr().out).startswith("KEEP")
    assert (worktree / "hidden" / "late.txt").exists()

    (worktree / "hidden" / "late.txt").unlink()
    run_reap(repo)
    line = line_for(capsys.readouterr().out)
    assert line.startswith("REAPED") and "0 ignored" in line, line
    assert not worktree.exists()


def test_a_removal_that_failed_is_finished_by_the_next_run(
    repo: Path,
    worktree: Path,
    store: RejectStore,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answer(store, _asked(repo, store, capsys))
    with monkeypatch.context() as patched:
        patched.setattr(WholeReap, "_drop_worktree", lambda _self, _path: "git said no")
        run_reap(repo)
    line = line_for(capsys.readouterr().out)
    assert line.startswith("KEEP") and "git said no" in line, line
    assert "half deleted" not in line

    run_reap(repo)
    line = line_for(capsys.readouterr().out)
    assert line.startswith("REAPED"), line
    assert not worktree.exists()
    assert len(read_ledger(repo / BranchesConfig().reject.ledger_path)) == 1
