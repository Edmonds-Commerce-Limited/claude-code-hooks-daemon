"""GitHub #1183: two runners with one login never both get the same issue as workable."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.daemon.issue_validity_cli import (
    EXIT_BLOCKED,
    EXIT_OK,
    EXIT_UNKNOWN,
    EXIT_USAGE,
    run_issue_validity,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, IssueValidityService
from claude_code_hooks_daemon.utils.workable_issues import read_workable, write_workable

ME = "lts-bob"
ISSUE = 7
OTHER_ISSUE = 8


class FakeGh:
    """Issues and their comments, shared by both runners."""

    def __init__(self) -> None:
        self.assignees: dict[int, list[str]] = {ISSUE: [], OTHER_ISSUE: []}
        self.comments: dict[int, dict[str, Any]] = {}
        self.comments_fail = False

    def _issue(self, number: int) -> dict[str, Any]:
        return {
            "number": number,
            "assignees": [{"login": login} for login in self.assignees[number]],
            "author": {"login": ME},
            "state": "OPEN",
            "labels": [],
        }

    def __call__(self, args: Sequence[str]) -> str:
        argv = list(args)
        if argv[:2] == ["api", "user"]:
            return ME
        if argv[:2] == ["api", "repos/{owner}/{repo}"]:
            return "false"
        if argv[:2] == ["issue", "view"]:
            return json.dumps(self._issue(int(argv[2])))
        if argv[:2] == ["issue", "list"]:
            return json.dumps([self._issue(number) for number in self.assignees])
        if argv[:2] == ["issue", "edit"]:
            if "--add-assignee" in argv:
                self.assignees[int(argv[2])] = [ME]
            return ""
        assert argv[0] == "api"
        return self._comment_call(argv)

    def _comment_call(self, argv: list[str]) -> str:
        if self.comments_fail:
            raise GhError("gh exited 1: HTTP 502")
        path = next(a for a in argv if a.startswith("repos/"))
        body = next((a.removeprefix("body=") for a in argv if a.startswith("body=")), "")
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if "DELETE" in argv:
            del self.comments[int(path.rsplit("/", 1)[-1])]
        elif "PATCH" in argv:
            self.comments[int(path.rsplit("/", 1)[-1])].update(body=body, updated_at=stamp)
        elif "POST" in argv:
            number = 1 + max(self.comments, default=0)
            self.comments[number] = {
                "id": number,
                "login": ME,
                "body": body,
                "updated_at": stamp,
                "issue": int(path.split("/")[-2]),
            }
        else:
            issue = int(path.split("/")[-2])
            return "\n".join(json.dumps(c) for c in self.comments.values() if c["issue"] == issue)
        return ""


@pytest.fixture
def gh() -> FakeGh:
    return FakeGh()


def _run(
    gh: FakeGh,
    runner: str | None,
    *,
    number: int | None = ISSUE,
    claim: bool = False,
    take_over: bool = False,
    as_json: bool = False,
    list_eligible: bool = False,
    park: bool = False,
    workable_cache: Path | None = None,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run_issue_validity(
        number=number,
        claim=claim,
        take_over=take_over,
        as_json=as_json,
        list_eligible=list_eligible,
        approved=(ME,),
        service=IssueValidityService(gh),
        stdout=out,
        stderr=err,
        workable_cache=workable_cache,
        park=park,
        runner=runner,
    )
    return code, out.getvalue(), err.getvalue()


def test_only_the_first_of_two_runners_gets_the_issue(gh: FakeGh) -> None:
    assert _run(gh, "aaaa", claim=True)[0] == EXIT_OK
    code, out, _ = _run(gh, "bbbb", claim=True)
    assert code == EXIT_BLOCKED
    assert "aaaa" in out
    assert "claimed issue" not in out


def test_the_runner_that_holds_it_may_ask_and_claim_again(gh: FakeGh) -> None:
    _run(gh, "aaaa", claim=True)
    assert _run(gh, "aaaa", claim=True)[0] == EXIT_OK
    assert _run(gh, "aaaa")[0] == EXIT_OK
    assert len(gh.comments) == 1


def test_a_check_without_a_claim_sees_the_other_runner_and_writes_nothing(gh: FakeGh) -> None:
    _run(gh, "aaaa", claim=True)
    code, out, _ = _run(gh, "bbbb", as_json=True)
    assert code == EXIT_BLOCKED
    assert json.loads(out)["verdict"] == "blocked"
    assert len(gh.comments) == 1


def test_an_issue_assigned_by_hand_is_valid_and_a_claim_takes_it(gh: FakeGh) -> None:
    gh.assignees[ISSUE] = [ME]
    assert _run(gh, "aaaa")[0] == EXIT_OK
    assert not gh.comments
    assert _run(gh, "aaaa", claim=True)[0] == EXIT_OK
    assert _run(gh, "bbbb")[0] == EXIT_BLOCKED


def test_a_takeover_names_the_claim_it_replaces(gh: FakeGh) -> None:
    _run(gh, "aaaa", claim=True)
    code, out, _ = _run(gh, "bbbb", claim=True, take_over=True)
    assert code == EXIT_OK
    assert "aaaa" in out
    assert _run(gh, "aaaa")[0] == EXIT_BLOCKED


def test_a_takeover_needs_the_claim_option(gh: FakeGh) -> None:
    assert _run(gh, "bbbb", take_over=True)[0] == EXIT_USAGE


def test_claims_that_cannot_be_read_are_never_a_yes(gh: FakeGh) -> None:
    gh.assignees[ISSUE] = [ME]
    gh.comments_fail = True
    assert _run(gh, "aaaa")[0] == EXIT_UNKNOWN
    assert _run(gh, "aaaa", claim=True)[0] == EXIT_UNKNOWN


def test_without_a_runner_name_the_login_alone_decides(gh: FakeGh) -> None:
    assert _run(gh, None, claim=True)[0] == EXIT_OK
    assert not gh.comments


def test_a_claim_no_longer_counts_once_the_login_is_not_the_assignee(gh: FakeGh) -> None:
    _run(gh, "aaaa", claim=True)
    gh.assignees[ISSUE] = []
    code, _, _ = _run(gh, "bbbb", claim=True)
    assert code == EXIT_OK
    assert _run(gh, "aaaa")[0] == EXIT_BLOCKED


def test_the_workable_list_leaves_out_what_the_other_runner_holds(
    gh: FakeGh, tmp_path: Path
) -> None:
    cache = tmp_path / "workable.json"
    _run(gh, "aaaa", claim=True)
    code, out, _ = _run(gh, "bbbb", number=None, list_eligible=True, workable_cache=cache)
    assert code == EXIT_OK
    assert f"#{ISSUE}\n" not in out
    assert f"#{OTHER_ISSUE}\n" in out
    written = read_workable(cache)
    assert written is not None and written.numbers == (OTHER_ISSUE,)
    _, own, _ = _run(gh, "aaaa", number=None, list_eligible=True)
    assert f"#{ISSUE}\n" in own


def test_an_issue_whose_claims_cannot_be_read_is_named_and_not_listed(gh: FakeGh) -> None:
    gh.assignees[ISSUE] = [ME]
    gh.comments_fail = True
    code, out, err = _run(gh, "aaaa", number=None, list_eligible=True)
    assert code == EXIT_OK
    assert f"#{ISSUE}\n" not in out
    assert f"#{ISSUE}" in err


def test_a_refused_claim_leaves_the_local_workable_list(gh: FakeGh, tmp_path: Path) -> None:
    cache = tmp_path / "workable.json"
    write_workable(cache, [ISSUE, OTHER_ISSUE], now=1.0)
    _run(gh, "aaaa", claim=True)
    _run(gh, "bbbb", claim=True, workable_cache=cache)
    left = read_workable(cache)
    assert left is not None and left.numbers == (OTHER_ISSUE,)


def test_parking_drops_the_claim(gh: FakeGh) -> None:
    _run(gh, "aaaa", claim=True)
    assert _run(gh, "aaaa", park=True)[0] == EXIT_OK
    assert not gh.comments
