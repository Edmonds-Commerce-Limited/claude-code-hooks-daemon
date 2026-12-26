"""GitHub #1183: a claim on an issue names the runner that holds it, not only its login."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from claude_code_hooks_daemon.utils.issue_claims import (
    CLAIM_LIFETIME,
    ClaimHeldElsewhere,
    IssueClaims,
    runner_name,
)

ME = "lts-bob"
NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
ISSUE = 7


class FakeComments:
    """The comment endpoints of one issue, as ``gh api`` answers them."""

    def __init__(self) -> None:
        self.comments: dict[int, dict[str, str]] = {}
        self.now = NOW
        self.next_id = 100
        self.calls: list[tuple[str, ...]] = []
        #: A comment another runner posts at the same moment, before ours.
        self.rival: str | None = None

    def add(self, body: str, login: str = ME, at: datetime | None = None) -> int:
        self.next_id += 1
        stamp = (at or self.now).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.comments[self.next_id] = {"login": login, "body": body, "updated_at": stamp}
        return self.next_id

    def __call__(self, args: Sequence[str]) -> str:
        argv = tuple(args)
        self.calls.append(argv)
        assert argv[0] == "api"
        if "DELETE" in argv:
            del self.comments[int(argv[-1].rsplit("/", 1)[-1])]
            return ""
        body = next((a.removeprefix("body=") for a in argv if a.startswith("body=")), None)
        if "POST" in argv:
            assert body is not None
            if self.rival is not None:
                self.add(self.rival)
                self.rival = None
            self.add(body)
            return ""
        if "PATCH" in argv:
            assert body is not None
            number = int(argv[argv.index("PATCH") + 1].rsplit("/", 1)[-1])
            self.comments[number]["body"] = body
            self.comments[number]["updated_at"] = self.now.strftime("%Y-%m-%dT%H:%M:%SZ")
            return ""
        assert argv[1] == f"repos/{{owner}}/{{repo}}/issues/{ISSUE}/comments"
        return "\n".join(
            json.dumps({"id": number, **comment}) for number, comment in self.comments.items()
        )


@pytest.fixture
def gh() -> FakeComments:
    return FakeComments()


def _claims(gh: FakeComments, runner: str) -> IssueClaims:
    return IssueClaims(gh, login=ME, runner=runner, clock=lambda: gh.now)


class TestClaim:
    def test_the_second_runner_with_the_same_login_is_told_who_holds_it(
        self, gh: FakeComments
    ) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        with pytest.raises(ClaimHeldElsewhere) as held:
            _claims(gh, "bbbb").claim(ISSUE)
        assert held.value.claim.runner == "aaaa"
        assert "aaaa" in str(held.value)
        assert len(gh.comments) == 1

    def test_the_holder_claims_again_in_the_same_comment(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        gh.now += timedelta(hours=20)
        _claims(gh, "aaaa").claim(ISSUE)
        assert len(gh.comments) == 1
        gh.now += timedelta(hours=20)
        with pytest.raises(ClaimHeldElsewhere):
            _claims(gh, "bbbb").claim(ISSUE)

    def test_a_claim_not_renewed_in_its_lifetime_is_free(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        gh.now += CLAIM_LIFETIME + timedelta(seconds=1)
        _claims(gh, "bbbb").claim(ISSUE)
        holder = _claims(gh, "bbbb").holder(ISSUE)
        assert holder is not None and holder.runner == "bbbb"

    def test_a_runner_that_comes_back_late_replaces_its_own_comment(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        gh.now += CLAIM_LIFETIME + timedelta(seconds=1)
        _claims(gh, "aaaa").claim(ISSUE)
        assert len(gh.comments) == 1

    def test_an_old_claim_renewed_late_does_not_beat_the_new_holder(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        gh.now += CLAIM_LIFETIME + timedelta(seconds=1)
        _claims(gh, "bbbb").claim(ISSUE)
        with pytest.raises(ClaimHeldElsewhere):
            _claims(gh, "aaaa").claim(ISSUE)

    def test_of_two_claims_at_one_moment_the_earlier_comment_wins(self, gh: FakeComments) -> None:
        other = FakeComments()
        _claims(other, "aaaa").claim(ISSUE)
        gh.rival = next(iter(other.comments.values()))["body"]
        with pytest.raises(ClaimHeldElsewhere) as held:
            _claims(gh, "bbbb").claim(ISSUE)
        assert held.value.claim.runner == "aaaa"
        assert len(gh.comments) == 1

    def test_two_runners_that_replace_one_claim_do_not_both_hold_it(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        old = _claims(gh, "bbbb").holder(ISSUE)
        _claims(gh, "bbbb").claim(ISSUE, replacing=old)
        with pytest.raises(ClaimHeldElsewhere) as held:
            _claims(gh, "cccc").claim(ISSUE, replacing=old)
        assert held.value.claim.runner == "bbbb"

    def test_a_replaced_claim_is_gone(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        _claims(gh, "bbbb").claim(ISSUE, replacing=_claims(gh, "bbbb").holder(ISSUE))
        holder = _claims(gh, "aaaa").holder(ISSUE)
        assert holder is not None and holder.runner == "bbbb"
        assert len(gh.comments) == 1


class TestReading:
    def test_a_marker_copied_by_another_login_counts_for_nothing(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        for comment in gh.comments.values():
            comment["login"] = "somebody"
        assert _claims(gh, "bbbb").holder(ISSUE) is None

    def test_a_comment_that_only_quotes_a_marker_is_no_claim(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        body = next(iter(gh.comments.values()))["body"]
        gh.comments.clear()
        gh.add("> " + body.replace("\n", "\n> ") + "\n\nThis is what it posts.")
        assert _claims(gh, "bbbb").holder(ISSUE) is None

    def test_an_issue_without_a_marker_has_no_holder(self, gh: FakeComments) -> None:
        gh.add("I take this one.")
        assert _claims(gh, "aaaa").holder(ISSUE) is None

    def test_an_answer_that_cannot_be_read_is_an_error(self) -> None:
        claims = IssueClaims(lambda _: "no json", login=ME, runner="aaaa", clock=lambda: NOW)
        with pytest.raises(GhError):
            claims.holder(ISSUE)


class TestRelease:
    def test_it_drops_only_the_runners_own_claim(self, gh: FakeComments) -> None:
        _claims(gh, "aaaa").claim(ISSUE)
        _claims(gh, "bbbb").release(ISSUE)
        assert len(gh.comments) == 1
        _claims(gh, "aaaa").release(ISSUE)
        assert not gh.comments


class TestRunnerName:
    def test_it_stays_the_same_in_one_checkout_and_differs_between_two(
        self, tmp_path: Path
    ) -> None:
        first = runner_name(tmp_path / "a")
        assert runner_name(tmp_path / "a") == first
        assert runner_name(tmp_path / "b") != first

    def test_it_does_not_publish_the_stored_id(self, tmp_path: Path) -> None:
        name = runner_name(tmp_path)
        assert all(
            name not in path.read_text(encoding="utf-8")
            for path in tmp_path.iterdir()
            if path.is_file()
        )

    def test_a_damaged_id_file_is_an_error_that_names_it(self, tmp_path: Path) -> None:
        runner_name(tmp_path)
        stored = next(tmp_path.iterdir())
        stored.write_text("", encoding="utf-8")
        with pytest.raises(OSError, match=stored.name):
            runner_name(tmp_path)
