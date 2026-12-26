"""A verified human approval deletes one unmerged published remote branch (Plan 00665 A6, O4).

Every clause of the owner's ruling has its own test: the approver is a declared human
verified on the bus; one remote, one branch and one full tip; used once; leased on that
tip; no ref created; and refused unless another remote branch already holds the tip.
Two shapes are accepted: a ``delete <branch>`` or closed-list agreement (``yes``, #937)
reply in a thread whose headline names the remote, branch and tip, and a top-level
``approve-delete <remote> <branch> <tip>``.
The bus is behind the ``read_line`` seam, so no test needs a live one.
"""

import hashlib
import json
import multiprocessing
import subprocess
from collections.abc import Callable, Mapping, Sequence
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_approved_delete as approved
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_approved_delete import (
    ApprovalRefusedError,
    approval_ledger,
    approval_statement,
    delete_approved_unmerged,
    parse_headline,
    shared_ledger_directory,
    statement_digest,
    thread_cite,
)
from claude_code_hooks_daemon.utils.human_approval import (
    ActClass,
    ApprovalCite,
    CiteLedger,
    LedgerOutcome,
    Refusal,
    TeamchatVerifyCli,
    VerifiedLine,
    VerifyFailure,
    parse_verify_answer,
    reply_digest_of,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandOutcome,
    CommandStatus,
    SessionSignals,
)
from tests.support.git_fixtures import git_setup_timeout, run_git

#: How long the race test waits for each worker process's result and exit; a hang guard.
_WORKER_SECONDS = 60.0
EVENT_ID = "$" + "A" * 43
OTHER_EVENT_ID = "$" + "B" * 43
CITE = ApprovalCite("team-a", EVENT_ID)
DELETE = frozenset({ActClass.DELETE})
Line = VerifiedLine | VerifyFailure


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


def _statement_line(
    tip: str,
    *,
    remote: str = "origin",
    name: str = "pub",
    human: bool = True,
    room: str = "questions",
    event: str = EVENT_ID,
) -> VerifiedLine:
    """A top-level ``approve-delete`` post."""
    text = approval_statement(remote, name, tip)
    return VerifiedLine(
        "team-a", event, room, human, "", 1, body_sha256=statement_digest(text), text=text
    )


def _thread_line(
    headline: str,
    *,
    reply: str = "delete pub",
    human: bool = True,
    question: str = "Q7",
    room: str = "questions",
    event: str = EVENT_ID,
    recorded_hash_of: str | None = None,
) -> VerifiedLine:
    """A ``delete <branch>`` reply in a thread (``recorded_hash_of``: hash another text)."""
    hashed = reply if recorded_hash_of is None else recorded_hash_of
    return VerifiedLine(
        "team-a",
        event,
        room,
        human,
        question,
        1,
        body_sha256=hashlib.sha256(hashed.encode("utf-8")).hexdigest(),
        headline=headline,
        reply_digest=reply_digest_of(reply),
        text=reply,
    )


def _headline(tip: str, ref: str = "origin/pub") -> str:
    return f"Delete {ref} at {tip}?"


def _reader(line: Line) -> Callable[[ApprovalCite], Line]:
    return lambda cite: line


def _run(
    clone: Path,
    line: Line,
    *,
    tip: str | None = None,
    name: str = "pub",
    ledger_dir: Path | None = None,
    config: BranchesConfig | None = None,
    cite: ApprovalCite = CITE,
) -> approved.ApprovedRemoval:
    return delete_approved_unmerged(
        clone,
        config or BranchesConfig(),
        "main",
        name,
        tip=tip,
        cite=cite,
        read_line=_reader(line),
        ledger=approval_ledger(ledger_dir or clone / ".approvals"),
    )


def _push_late_commit(clone: Path) -> None:
    run_git(clone, "checkout", "-q", "pub")
    (clone / "late.txt").write_text("late\n", encoding="utf-8")
    run_git(clone, "add", "late.txt")
    run_git(clone, "commit", "-m", "late")
    run_git(clone, "push", "origin", "pub")
    run_git(clone, "checkout", "-q", "main")


def _bus_answer(
    text: str, *, human: bool, question: str = "none", headline: str | None = None
) -> str:
    """A real-shaped ``teamchat verify`` record."""
    return json.dumps(
        {
            "kind": "verified",
            "v": 1,
            "team": "team-a",
            "id": EVENT_ID,
            "item": "item-1",
            "from": "someone",
            "room": "questions",
            "text": text,
            "body_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "sent_ms": 1_795_000_000_000,
            "human": human,
            "question": question,
            "headline": headline,
        }
    )


# --- the happy path, both shapes ----------------------------------------------------


def test_a_thread_reply_deletes_the_branch_at_the_headline_tip(clone: Path, tip: str) -> None:
    removal = _run(clone, _thread_line(_headline(tip)))
    assert (removal.remote, removal.name, removal.tip) == ("origin", "pub", tip)
    assert "refs/heads/pub" not in _heads(clone)
    assert "refs/heads/keeper" in _heads(clone)


def test_a_thread_reply_is_case_insensitive(clone: Path, tip: str) -> None:
    _run(clone, _thread_line(_headline(tip), reply="Delete PUB"))
    assert "refs/heads/pub" not in _heads(clone)


def test_a_given_tip_that_matches_the_headline_is_accepted(clone: Path, tip: str) -> None:
    _run(clone, _thread_line(_headline(tip)), tip=tip)
    assert "refs/heads/pub" not in _heads(clone)


def test_a_top_level_approval_post_deletes_the_branch_at_its_tip(clone: Path, tip: str) -> None:
    removal = _run(clone, _statement_line(tip), tip=tip)
    assert removal.tip == tip
    assert "refs/heads/pub" not in _heads(clone)


# --- the headline, strictly ---------------------------------------------------------


def test_the_statement_names_remote_branch_and_full_tip(tip: str) -> None:
    assert approval_statement("origin", "pub", tip) == f"approve-delete origin pub {tip}"
    assert statement_digest("x") == hashlib.sha256(b"x").hexdigest()


def test_a_headline_names_one_remote_branch_and_one_tip(tip: str) -> None:
    assert parse_headline(_headline(tip)) == ("origin", "pub", tip)
    assert parse_headline(f"Remove origin/fix/a-b ({tip.upper()})") == ("origin", "fix/a-b", tip)


@pytest.mark.parametrize(
    "headline",
    [
        "Delete origin/pub?",
        "Delete pub at {tip}?",
        "Delete origin/pub and origin/keeper at {tip}?",
        "Delete origin/pub at {tip} or {other}?",
        "",
    ],
)
def test_a_headline_with_zero_or_several_candidates_names_nothing(headline: str, tip: str) -> None:
    assert parse_headline(headline.format(tip=tip, other="f" * 40)) is None


def test_a_headline_naming_zero_candidates_is_refused(clone: Path) -> None:
    with pytest.raises(ApprovalRefusedError, match="headline"):
        _run(clone, _thread_line("Please delete the branch"))
    assert "refs/heads/pub" in _heads(clone)


def test_a_headline_naming_several_candidates_is_refused(clone: Path, tip: str) -> None:
    other = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="headline"):
        _run(clone, _thread_line(f"Delete origin/pub at {tip} or {other}?"))
    assert "refs/heads/pub" in _heads(clone)


def test_a_headline_tip_that_is_not_the_live_tip_is_refused(clone: Path) -> None:
    other = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, _thread_line(_headline(other)))
    assert "refs/heads/pub" in _heads(clone)


def test_a_headline_naming_another_branch_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="keeper"):
        _run(clone, _thread_line(_headline(tip, "origin/keeper")))
    assert "refs/heads/pub" in _heads(clone)


def test_a_headline_naming_another_remote_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="elsewhere"):
        _run(clone, _thread_line(_headline(tip, "elsewhere/pub")))
    assert "refs/heads/pub" in _heads(clone)


def test_a_given_tip_that_differs_from_the_headline_is_refused(clone: Path, tip: str) -> None:
    other = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="--tip"):
        _run(clone, _thread_line(_headline(tip)), tip=other)
    assert "refs/heads/pub" in _heads(clone)


# --- the reply, strictly ------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "yes",
        "Yes",
        " approved ",
        "approve",
        "Go ahead",
        "delete pub",
        "Yes.",
        "yes!",
        "`delete pub`",
        '"yes"',
    ],
)
def test_a_closed_list_agreement_reply_deletes_at_the_headline_tip(
    clone: Path, tip: str, reply: str
) -> None:
    """#937: the headline binds the act, so a plain verified yes to it is the approval."""
    removal = _run(clone, _thread_line(_headline(tip), reply=reply))
    assert (removal.remote, removal.name, removal.tip) == ("origin", "pub", tip)
    assert "refs/heads/pub" not in _heads(clone)


@pytest.mark.parametrize(
    "reply",
    [
        "delete keeper",
        "delete pub now",
        "please delete pub",
        "delete  pub",
        "yes but not yet",
        "yes?",
        "yes, but wait until Friday",
        "yes. not this one",
        "delete pub?",
        "go ahead with the other one",
        "y",
        "ok",
        "no",
        "",
    ],
)
def test_a_reply_outside_the_closed_list_is_refused_and_named(
    clone: Path, tip: str, reply: str
) -> None:
    with pytest.raises(ApprovalRefusedError) as refused:
        _run(clone, _thread_line(_headline(tip), reply=reply))
    assert "the reply" in str(refused.value)
    assert "`yes`" in str(refused.value) and "`delete pub`" in str(refused.value)
    assert "refs/heads/pub" in _heads(clone)


def test_the_printed_question_is_one_whose_answers_count(clone: Path, tip: str) -> None:
    """#860: the accepted words reach the human before the answer, not after it."""
    question = approved.approval_question(clone, BranchesConfig(), "main", "pub")
    assert question is not None
    headline = question.split("`")[1]
    assert "Answer with exactly: yes, or delete pub" in question
    _run(clone, _thread_line(headline, reply="yes"))
    assert "refs/heads/pub" not in _heads(clone)
    for name in ("nowhere", "main"):
        assert approved.approval_question(clone, BranchesConfig(), "main", name) is None


def test_a_yes_in_a_thread_whose_headline_names_no_branch_says_what_to_ask(clone: Path) -> None:
    """#937: verify returns the original headline, so a retitle is not seen; say the form."""
    with pytest.raises(ApprovalRefusedError) as refused:
        _run(clone, _thread_line("Can I remove the leaked branch?", reply="yes"))
    message = str(refused.value)
    assert "Can I remove the leaked branch?" in message
    assert "Delete origin/pub at <40-hex tip>" in message
    assert "refs/heads/pub" in _heads(clone)


@pytest.mark.parametrize(
    "headline",
    [
        "Keep origin/pub at {tip}?",
        "origin/pub at {tip}: delete it, or park it?",
        "Is origin/pub at {tip} still needed?",
        "Delete origin/pub at {tip} or park it?",
        "Do not delete origin/pub at {tip}?",
        "Remove origin/pub ({tip})",
    ],
)
def test_a_yes_counts_only_under_the_canonical_delete_headline(
    clone: Path, tip: str, headline: str
) -> None:
    """A bare yes has no verb, so the headline must be exactly the delete question (.2)."""
    with pytest.raises(ApprovalRefusedError) as refused:
        _run(clone, _thread_line(headline.format(tip=tip), reply="yes"))
    assert "Delete origin/pub at <40-hex tip>" in str(refused.value)
    assert "refs/heads/pub" in _heads(clone)


@pytest.mark.parametrize(
    "headline",
    ["Delete origin/pub at {tip}", "delete origin/pub at {tip}?", "Delete origin/pub at {tip}."],
)
def test_a_yes_under_the_canonical_headline_deletes(clone: Path, tip: str, headline: str) -> None:
    _run(clone, _thread_line(headline.format(tip=tip), reply="yes"))
    assert "refs/heads/pub" not in _heads(clone)


def test_delete_branch_reply_still_works_under_a_free_form_headline(clone: Path, tip: str) -> None:
    """The ``delete <branch>`` reply carries its own verb, so any binding headline serves."""
    _run(clone, _thread_line(f"Remove origin/pub ({tip})?", reply="delete pub"))
    assert "refs/heads/pub" not in _heads(clone)


def test_a_yes_given_after_a_retitle_binds_only_the_first_headline(clone: Path, tip: str) -> None:
    """Residual: verify returns the headline as first asked (A), never a retitle (B).

    A yes given to a thread retitled to name ``keeper`` is read against the first
    headline naming ``pub``, so it can never delete ``keeper``.
    """
    first = _headline(tip)
    with pytest.raises(ApprovalRefusedError, match="origin/pub"):
        _run(clone, _thread_line(first, reply="yes"), name="keeper")
    assert "refs/heads/keeper" in _heads(clone)


def test_a_yes_in_another_branchs_thread_is_refused_naming_both(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError) as refused:
        _run(clone, _thread_line(_headline(tip, "origin/keeper"), reply="yes"))
    assert "origin/keeper" in str(refused.value) and "origin/pub" in str(refused.value)
    assert "refs/heads/pub" in _heads(clone)


def test_a_yes_to_a_headline_with_a_stale_tip_is_refused(clone: Path) -> None:
    other = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, _thread_line(_headline(other), reply="yes"))
    assert "refs/heads/pub" in _heads(clone)


def test_a_yes_from_a_non_human_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        _run(clone, _thread_line(_headline(tip), reply="yes", human=False))
    assert "refs/heads/pub" in _heads(clone)


def test_a_yes_as_a_top_level_post_is_refused(clone: Path) -> None:
    """Outside a thread nothing names the act, so only the full statement counts."""
    line = VerifiedLine(
        "team-a",
        EVENT_ID,
        "questions",
        True,
        "",
        1,
        body_sha256=statement_digest("yes"),
        text="yes",
    )
    with pytest.raises(ApprovalRefusedError, match="approve-delete"):
        _run(clone, line)
    assert "refs/heads/pub" in _heads(clone)


# --- the approver is a declared human on the bus ------------------------------------


def test_a_reply_from_a_non_human_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        _run(clone, _thread_line(_headline(tip), human=False))
    assert "refs/heads/pub" in _heads(clone)


def test_a_post_from_a_non_human_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        _run(clone, _statement_line(tip, human=False), tip=tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_line_outside_the_questions_room_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="questions room"):
        _run(clone, _thread_line(_headline(tip), room="general"))
    assert "refs/heads/pub" in _heads(clone)


def test_a_line_about_another_event_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="another team or line"):
        _run(clone, _statement_line(tip, event=OTHER_EVENT_ID), tip=tip)


def test_the_bus_refusal_is_relayed(clone: Path) -> None:
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        _run(clone, VerifyFailure(Refusal.NOT_HUMAN))
    assert "refs/heads/pub" in _heads(clone)


def test_a_multi_team_seat_verifies_with_the_cited_team_and_deletes(clone: Path, tip: str) -> None:
    """A fake teamchat exits 64 (ambiguous-team) unless ``--team <team>`` is in argv."""
    calls: list[tuple[str, ...]] = []
    answer = _bus_answer(approval_statement("origin", "pub", tip), human=True)

    def multi_team_runner(
        args: Sequence[str], env_overlay: Mapping[str, str], timeout: float
    ) -> CommandOutcome:
        calls.append(tuple(args))
        if "--team" not in args:
            return CommandOutcome(CommandStatus.EXITED, exit_code=64)
        return CommandOutcome(CommandStatus.OK, answer, 0)

    signals = SessionSignals(runtime="/run/fake-runtime", kit="/opt/fake-kit")
    removal = delete_approved_unmerged(
        clone,
        BranchesConfig(),
        "main",
        "pub",
        tip=tip,
        cite=CITE,
        read_line=approved.bus_reader(signals, TeamchatVerifyCli(runner=multi_team_runner)),
        ledger=approval_ledger(clone / ".approvals"),
    )
    assert removal.name == "pub"
    assert calls[0][-2:] == ("--team", "team-a")
    assert "refs/heads/pub" not in _heads(clone)


def test_an_agents_perfect_approval_line_is_refused_by_the_real_parser(
    clone: Path, tip: str
) -> None:
    """A real-shaped bus answer, human:false, whose text is a perfect approval line."""
    answer = _bus_answer(approval_statement("origin", "pub", tip), human=False)
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        delete_approved_unmerged(
            clone,
            BranchesConfig(),
            "main",
            "pub",
            tip=tip,
            cite=CITE,
            read_line=lambda cite: parse_verify_answer(answer, cite),
            ledger=approval_ledger(clone / ".approvals"),
        )
    assert "refs/heads/pub" in _heads(clone)


def test_an_agents_perfect_thread_reply_is_refused_by_the_real_parser(
    clone: Path, tip: str
) -> None:
    answer = _bus_answer("delete pub", human=False, question="Q7", headline=_headline(tip))
    with pytest.raises(ApprovalRefusedError, match="declared human"):
        delete_approved_unmerged(
            clone,
            BranchesConfig(),
            "main",
            "pub",
            tip=None,
            cite=CITE,
            read_line=lambda cite: parse_verify_answer(answer, cite),
            ledger=approval_ledger(clone / ".approvals"),
        )
    assert "refs/heads/pub" in _heads(clone)


def test_the_real_parser_carries_the_body_hash_through(tip: str) -> None:
    text = approval_statement("origin", "pub", tip)
    line = parse_verify_answer(_bus_answer(text, human=True), CITE)
    assert isinstance(line, VerifiedLine)
    assert line.body_sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert line.body_sha256 == statement_digest(text)


def test_the_real_parser_carries_the_headline_and_reply_digest_through(tip: str) -> None:
    headline = _headline(tip)
    line = parse_verify_answer(
        _bus_answer("Delete PUB", human=True, question="Q7", headline=headline), CITE
    )
    assert isinstance(line, VerifiedLine)
    assert (line.question, line.headline) == ("Q7", headline)
    assert line.reply_digest == reply_digest_of("delete pub")


def test_a_real_parsed_thread_reply_deletes_the_branch(clone: Path, tip: str) -> None:
    answer = _bus_answer("delete pub", human=True, question="Q7", headline=_headline(tip))
    delete_approved_unmerged(
        clone,
        BranchesConfig(),
        "main",
        "pub",
        tip=None,
        cite=CITE,
        read_line=lambda cite: parse_verify_answer(answer, cite),
        ledger=approval_ledger(clone / ".approvals"),
    )
    assert "refs/heads/pub" not in _heads(clone)


# --- one remote, one branch, one full tip -------------------------------------------


def test_a_short_sha_does_not_match(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="40"):
        _run(clone, _statement_line(tip[:12]), tip=tip[:12])
    assert "refs/heads/pub" in _heads(clone)


def test_a_post_deletes_at_the_tip_its_text_names_without_a_given_tip(
    clone: Path, tip: str
) -> None:
    removal = _run(clone, _statement_line(tip))
    assert removal.tip == tip
    assert "refs/heads/pub" not in _heads(clone)


def test_a_given_tip_that_differs_from_the_posts_tip_is_refused(clone: Path, tip: str) -> None:
    other = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="--tip"):
        _run(clone, _statement_line(tip), tip=other)
    assert "refs/heads/pub" in _heads(clone)


def test_a_post_whose_text_does_not_match_its_hash_is_refused(clone: Path, tip: str) -> None:
    line = _statement_line(tip)
    forged = VerifiedLine(
        line.team,
        line.event_id,
        line.room,
        True,
        "",
        1,
        body_sha256=line.body_sha256,
        text=approval_statement("origin", "pub", "f" * 40),
    )
    with pytest.raises(ApprovalRefusedError, match="hash"):
        _run(clone, forged)
    assert "refs/heads/pub" in _heads(clone)


def test_a_post_with_extra_words_is_refused(clone: Path, tip: str) -> None:
    text = f"{approval_statement('origin', 'pub', tip)} please"
    line = VerifiedLine(
        "team-a", EVENT_ID, "questions", True, "", 1, body_sha256=statement_digest(text), text=text
    )
    with pytest.raises(ApprovalRefusedError, match="approve-delete"):
        _run(clone, line)
    assert "refs/heads/pub" in _heads(clone)


def test_a_real_parsed_post_deletes_at_its_tip_without_a_given_tip(clone: Path, tip: str) -> None:
    answer = _bus_answer(approval_statement("origin", "pub", tip), human=True)
    delete_approved_unmerged(
        clone,
        BranchesConfig(),
        "main",
        "pub",
        tip=None,
        cite=CITE,
        read_line=lambda cite: parse_verify_answer(answer, cite),
        ledger=approval_ledger(clone / ".approvals"),
    )
    assert "refs/heads/pub" not in _heads(clone)


def test_a_sha_that_is_not_the_branch_tip_does_not_match(clone: Path) -> None:
    keeper_tip = _out(clone, "rev-parse", "origin/keeper")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, _statement_line(keeper_tip), tip=keeper_tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_different_remote_does_not_match(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError):
        _run(clone, _statement_line(tip), tip=tip, config=BranchesConfig(remote="elsewhere"))
    assert "refs/heads/pub" in _heads(clone)


@pytest.mark.parametrize(
    ("remote", "name"), [("elsewhere", "pub"), ("origin", "other")], ids=["remote", "branch"]
)
def test_a_post_naming_another_remote_or_branch_is_refused(
    clone: Path, tip: str, remote: str, name: str
) -> None:
    with pytest.raises(ApprovalRefusedError, match="approve-delete"):
        _run(clone, _statement_line(tip, remote=remote, name=name), tip=tip)
    assert "refs/heads/pub" in _heads(clone)


def test_a_post_naming_a_short_sha_is_refused(clone: Path, tip: str) -> None:
    with pytest.raises(ApprovalRefusedError, match="40-hex"):
        _run(clone, _statement_line(tip[:12]), tip=tip)
    assert "refs/heads/pub" in _heads(clone)


# --- used once, durably, before the push --------------------------------------------


def test_an_approval_is_used_once(clone: Path, tip: str) -> None:
    line = _thread_line(_headline(tip))
    _run(clone, line)
    run_git(clone, "push", "origin", f"{tip}:refs/heads/pub")
    with pytest.raises(ApprovalRefusedError, match="already used"):
        _run(clone, line)
    assert "refs/heads/pub" in _heads(clone)


def test_the_consumption_is_recorded_durably(clone: Path, tip: str, tmp_path: Path) -> None:
    ledger_dir = tmp_path / "state"
    _run(clone, _thread_line(_headline(tip)), ledger_dir=ledger_dir)
    recorded = ledger_dir / approved.LEDGER_FILE_NAME
    assert recorded.is_file()
    assert "thread:Q7" in recorded.read_text(encoding="utf-8")


def test_two_replies_in_one_thread_are_one_approval(clone: Path, tip: str) -> None:
    _run(clone, _thread_line(_headline(tip)))
    run_git(clone, "push", "origin", f"{tip}:refs/heads/pub")
    second = ApprovalCite("team-a", OTHER_EVENT_ID)
    with pytest.raises(ApprovalRefusedError, match="already used"):
        _run(clone, _thread_line(_headline(tip), event=OTHER_EVENT_ID), cite=second)
    assert "refs/heads/pub" in _heads(clone)


def test_a_reply_in_another_thread_is_a_separate_approval(clone: Path, tip: str) -> None:
    _run(clone, _thread_line(_headline(tip), question="Q7"))
    run_git(clone, "push", "origin", f"{tip}:refs/heads/pub")
    second = ApprovalCite("team-a", OTHER_EVENT_ID)
    _run(clone, _thread_line(_headline(tip), question="Q8", event=OTHER_EVENT_ID), cite=second)
    assert "refs/heads/pub" not in _heads(clone)


def test_a_reply_whose_text_does_not_match_its_hash_is_refused(clone: Path, tip: str) -> None:
    line = _thread_line(_headline(tip), recorded_hash_of="something else")
    with pytest.raises(ApprovalRefusedError, match="hash"):
        _run(clone, line)
    assert "refs/heads/pub" in _heads(clone)


def test_the_consumption_is_recorded_before_the_push(
    clone: Path, tip: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def failing_push(*args: object, **kwargs: object) -> tuple[list[str], list[str]]:
        raise RuntimeError("push failed")

    monkeypatch.setattr(approved, "push_leased_deletes", failing_push)
    ledger_dir = tmp_path / "state"
    with pytest.raises(RuntimeError, match="push failed"):
        _run(clone, _thread_line(_headline(tip)), ledger_dir=ledger_dir)
    assert "thread:Q7" in (ledger_dir / approved.LEDGER_FILE_NAME).read_text(encoding="utf-8")
    key = thread_cite(CITE, "Q7")
    assert approval_ledger(ledger_dir).used(key, DELETE) is LedgerOutcome.ALREADY_USED
    assert "refs/heads/pub" in _heads(clone)


def _consume_many(
    directory: Path, barrier: Barrier, results: "Queue[list[str]]", count: int
) -> None:
    ledger = approval_ledger(directory)
    barrier.wait()
    outcomes = [
        ledger.consume(ApprovalCite("team-a", "$" + f"{n:043d}"), DELETE).value
        for n in range(count)
    ]
    results.put(outcomes)


def test_two_processes_cannot_both_consume_one_approval(tmp_path: Path) -> None:
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(2)
    results: Queue[list[str]] = context.Queue()
    count = 40
    workers = [
        context.Process(target=_consume_many, args=(tmp_path, barrier, results, count))
        for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    outcomes = [outcome for _ in workers for outcome in results.get(timeout=_WORKER_SECONDS)]
    for worker in workers:
        worker.join(timeout=_WORKER_SECONDS)
    assert outcomes.count(LedgerOutcome.CONSUMED.value) == count
    assert outcomes.count(LedgerOutcome.ALREADY_USED.value) == count
    recorded = json.loads((tmp_path / approved.LEDGER_FILE_NAME).read_text(encoding="utf-8"))
    assert len(recorded["used"]) == count


# --- one ledger for every worktree of the repository --------------------------------


def test_every_worktree_shares_one_ledger_directory(clone: Path, tmp_path: Path) -> None:
    other = tmp_path / "second-worktree"
    run_git(clone, "worktree", "add", "-b", "second", str(other), "main")
    assert shared_ledger_directory(other) == shared_ledger_directory(clone)
    assert not str(shared_ledger_directory(other)).startswith(str(other))


def test_a_consumption_from_one_worktree_is_refused_from_another(
    clone: Path, tmp_path: Path
) -> None:
    other = tmp_path / "second-worktree"
    run_git(clone, "worktree", "add", "-b", "second", str(other), "main")
    first: CiteLedger = approval_ledger(shared_ledger_directory(clone))
    second: CiteLedger = approval_ledger(shared_ledger_directory(other))
    assert first.consume(CITE, DELETE) is LedgerOutcome.CONSUMED
    assert second.consume(CITE, DELETE) is LedgerOutcome.ALREADY_USED


# --- the delete itself: leased, no refs, a holder -----------------------------------


def test_a_moved_tip_lapses_the_approval_under_the_lease(
    clone: Path, tip: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = approved.live_heads

    def listing_then_move(directory: Path, remote: str, *, timeout: float) -> dict[str, str] | None:
        result = real(directory, remote, timeout=timeout)
        _push_late_commit(clone)
        return result

    monkeypatch.setattr(approved, "live_heads", listing_then_move)
    with pytest.raises(ApprovalRefusedError, match="refused"):
        _run(clone, _thread_line(_headline(tip)))
    assert "refs/heads/pub" in _heads(clone)


def test_a_tip_that_already_moved_is_refused(clone: Path, tip: str) -> None:
    _push_late_commit(clone)
    run_git(clone, "fetch", "origin")
    with pytest.raises(ApprovalRefusedError, match="tip"):
        _run(clone, _thread_line(_headline(tip)))
    assert "refs/heads/pub" in _heads(clone)


def test_the_delete_creates_no_ref(clone: Path, tip: str) -> None:
    before = set(_out(clone, "for-each-ref", "--format=%(refname)").splitlines())
    _run(clone, _thread_line(_headline(tip)))
    after = set(_out(clone, "for-each-ref", "--format=%(refname)").splitlines())
    assert after <= before
    assert _out(clone, "tag", "--list") == ""


def test_the_approval_and_the_leased_delete_are_the_proof_no_holder_is_needed(
    clone: Path, tip: str
) -> None:
    run_git(clone, "push", "origin", "--delete", "keeper")
    run_git(clone, "fetch", "--prune", "origin")
    _run(clone, _thread_line(_headline(tip)))
    assert "refs/heads/pub" not in _heads(clone)


def test_a_holder_that_moved_on_the_remote_does_not_matter(clone: Path, tip: str) -> None:
    origin = _out(clone, "remote", "get-url", "origin")
    main_sha = _out(clone, "rev-parse", "origin/main")
    run_git(clone, "--git-dir", origin, "update-ref", "refs/heads/keeper", main_sha)
    _run(clone, _thread_line(_headline(tip)))
    assert "refs/heads/pub" not in _heads(clone)


def test_an_approval_that_names_no_full_tip_is_refused(clone: Path, tip: str) -> None:
    short = approval_statement("origin", "pub", tip[:12])
    line = VerifiedLine(
        "team-a",
        EVENT_ID,
        "questions",
        True,
        "",
        1,
        body_sha256=statement_digest(short),
        text=short,
    )
    with pytest.raises(ApprovalRefusedError, match="40-hex"):
        _run(clone, line, tip=tip)
    assert "refs/heads/pub" in _heads(clone)


def _publish_from_pub(clone: Path, name: str) -> str:
    """Publish ``name`` at ``pub``'s tip; return that tip."""
    run_git(clone, "push", "origin", f"origin/pub:refs/heads/{name}")
    run_git(clone, "fetch", "origin")
    return _out(clone, "rev-parse", f"origin/{name}")


def _post(tip: str, name: str) -> VerifiedLine:
    return _statement_line(tip, name=name)


def test_an_unmerged_release_line_is_not_deleted_on_approval(clone: Path) -> None:
    release_tip = _publish_from_pub(clone, "release/1")
    with pytest.raises(ApprovalRefusedError, match="release"):
        _run(clone, _post(release_tip, "release/1"), tip=release_tip, name="release/1")
    assert "refs/heads/release/1" in _heads(clone)


def test_a_merged_release_line_is_deleted_on_approval(clone: Path) -> None:
    main_tip = _out(clone, "rev-parse", "origin/main")
    run_git(clone, "push", "origin", "origin/main:refs/heads/release/0")
    run_git(clone, "fetch", "origin")
    _run(clone, _post(main_tip, "release/0"), tip=main_tip, name="release/0")
    assert "refs/heads/release/0" not in _heads(clone)


def test_an_unmerged_integration_line_is_not_deleted_on_approval(clone: Path, tip: str) -> None:
    config = BranchesConfig(integration_lines=["pub"])
    with pytest.raises(ApprovalRefusedError, match="integration"):
        _run(clone, _post(tip, "pub"), tip=tip, config=config)
    assert "refs/heads/pub" in _heads(clone)


def test_a_protected_name_is_not_deleted_on_approval(clone: Path, tip: str) -> None:
    config = BranchesConfig(protected_names=["pub"])
    with pytest.raises(ApprovalRefusedError, match="protected"):
        _run(clone, _post(tip, "pub"), tip=tip, config=config)
    assert "refs/heads/pub" in _heads(clone)


def test_an_exempt_name_is_not_deleted_on_approval(clone: Path, tip: str) -> None:
    config = BranchesConfig(exempt=["pub"])
    with pytest.raises(ApprovalRefusedError, match="exempt"):
        _run(clone, _post(tip, "pub"), tip=tip, config=config)
    assert "refs/heads/pub" in _heads(clone)


def test_a_ledgered_branch_is_not_deleted_on_approval(clone: Path, tip: str) -> None:
    add_active_wip(clone, "pub", "seat-a", "still in use", remote="origin")
    with pytest.raises(ApprovalRefusedError):
        _run(clone, _post(tip, "pub"), tip=tip)
    assert "refs/heads/pub" in _heads(clone)


def test_the_default_branch_is_never_deleted(clone: Path) -> None:
    main_tip = _out(clone, "rev-parse", "origin/main")
    line = _thread_line(_headline(main_tip, "origin/main"), reply="delete main")
    with pytest.raises(ApprovalRefusedError, match="default"):
        _run(clone, line, name="main")
    assert "refs/heads/main" in _heads(clone)
