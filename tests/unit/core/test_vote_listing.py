"""A removal vote on a large branch has a short prompt and short answers (GitHub #1127).

The prompt has to be passed on byte for byte and answered item by item. Past a fixed size the
items go into a file in the state store, numbered; the prompt names the file and its sha256,
and one line of the answer may cover a range of numbers. Every item is still covered, and a
test, plan, documentation or configuration file is never conceded as part of a range.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_CONCEDE,
    DECISION_KEEP,
    IssuedRequest,
    RejectRefusedError,
    RejectRequest,
    RejectStore,
    dispatch_problems,
    issue_requests,
    parse_verdict_reply,
    record_review_stop,
)
from claude_code_hooks_daemon.core.branch_reject import _coverage_problems as coverage_problems
from claude_code_hooks_daemon.core.vote_listing import MAX_INLINE_CHARS, numbers
from tests.unit.core.test_branch_reject import NOW, REASONS, _issue, config, repo, store
from tests.unit.core.test_branch_reject_decider import _route
from tests.unit.core.test_branch_reject_dispatch import _call
from tests.unit.core.test_branch_reject_recorder import NO_LOOKUPS, _admit, _facts, _stop

__all__ = ["config", "repo", "store"]

_COMMITS = 600
_FILES = 350
_TOTAL = _COMMITS + _FILES
_TEST_FILE = "tests/test_big.py"


def _stream() -> str:
    """A fast-import stream: ``big`` with 600 commits on 350 files, one a test."""
    parts: list[str] = []
    for index in range(_COMMITS):
        subject = f"Own work {index}"
        parts.append(
            f"commit refs/heads/big\ncommitter T <t@example.com> {1700000000 + index} +0000\n"
            f"data {len(subject)}\n{subject}\n"
        )
        if index == 0:
            parts.append("from refs/heads/main\n")
        number = index % _FILES
        path = f"src/own_{number:03}.py" if number else _TEST_FILE
        body = f"value = {index}\n"
        parts.append(f"M 100644 inline {path}\ndata {len(body)}\n{body}\n")
    return "".join(parts)


@pytest.fixture
def big(repo: Path) -> Path:
    subprocess.run(
        ["git", "-C", str(repo), "fast-import", "--quiet"],
        input=_stream(),
        text=True,
        check=True,
        capture_output=True,
    )
    return repo


@pytest.fixture
def issued(big: Path, store: RejectStore, config: BranchRejectConfig) -> IssuedRequest:
    (request,) = issue_requests(big, "big", _route(big, store, config), reasons=REASONS)
    return request


@pytest.fixture
def coverage(
    issued: IssuedRequest, big: Path, store: RejectStore
) -> Callable[[list[str]], list[str]]:
    """What the coverage rule says of a reply made of the given lines."""
    verdict = _issue(big, store, branch="big")

    def judge(lines: list[str]) -> list[str]:
        items, _ = parse_verdict_reply(_block(issued.request, *lines), issued.request)
        return coverage_problems(replace(verdict, items=items))

    return judge


def _block(request: RejectRequest, *lines: str, listing: str = "") -> str:
    return "\n".join(
        [
            f"BRANCH-REJECT-VERDICT nonce={request.nonce} tip={request.tip}",
            f"inventory {listing or request.listing_sha256}",
            *lines,
            "END-BRANCH-REJECT-VERDICT",
        ]
    )


#: A concession of every item. The test file sorts last and has its own line and citation.
_WHOLE = [
    f"items 1-{_TOTAL - 1} concede: an abandoned experiment",
    f"items {_TOTAL} concede: superseded superseded-by: path:README.md",
    "overall concede",
]


class TestThePrompt:
    def test_it_stays_short_and_names_the_file(
        self, issued: IssuedRequest, store: RejectStore
    ) -> None:
        assert len(issued.prompt) < MAX_INLINE_CHARS
        assert str(store.listing_path(issued.request.nonce)) in issued.prompt
        assert issued.request.listing_sha256 in issued.prompt
        assert "Own work 5" not in issued.prompt

    def test_the_file_numbers_every_item(self, issued: IssuedRequest, store: RejectStore) -> None:
        lines = store.listing_path(issued.request.nonce).read_text().splitlines()

        assert len(lines) == _TOTAL
        assert lines[0].startswith(f"1 commit {issued.request.inventory.commits[0]} Own work ")
        assert lines[-1] == f"{_TOTAL} path {_TEST_FILE}"

    def test_the_stored_request_reads_back_equal(
        self, issued: IssuedRequest, store: RejectStore
    ) -> None:
        assert store.read_request(issued.request.nonce) == issued.request

    def test_a_small_branch_keeps_its_list_in_the_prompt(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        (small,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)

        assert "src/feature.py" in small.prompt
        assert "listing_sha256" not in small.request.to_dict()
        assert not store.listing_path(small.request.nonce).exists()

    def test_the_decider_reads_vote_two_in_the_file(
        self, big: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(big, store, branch="big", decision=DECISION_KEEP)

        (decider,) = issue_requests(big, "big", _route(big, store, config), reasons=REASONS)

        assert decider.request.vote == 3
        assert len(decider.prompt) < MAX_INLINE_CHARS
        text = store.listing_path(decider.request.nonce).read_text()
        assert text.count(" keep: ") == _TOTAL


class TestTheDispatch:
    def test_the_file_as_written_is_admitted(
        self, issued: IssuedRequest, store: RejectStore
    ) -> None:
        assert dispatch_problems(_call(issued.prompt), store) == []

    def test_a_changed_file_is_refused(self, issued: IssuedRequest, store: RejectStore) -> None:
        path = store.listing_path(issued.request.nonce)
        path.write_text(path.read_text().replace("Own work 7", "Nothing"))

        (problem,) = dispatch_problems(_call(issued.prompt), store)

        assert str(path) in problem
        assert "request the vote again" in problem

    def test_a_missing_file_is_refused(self, issued: IssuedRequest, store: RejectStore) -> None:
        store.listing_path(issued.request.nonce).unlink()

        (problem,) = dispatch_problems(_call(issued.prompt), store)

        assert "could not be read" in problem


class TestTheAnswer:
    def test_one_line_covers_a_range(self, coverage: Callable[[list[str]], list[str]]) -> None:
        assert coverage(_WHOLE) == []

    def test_an_item_in_no_range_is_named(
        self, issued: IssuedRequest, coverage: Callable[[list[str]], list[str]]
    ) -> None:
        (problem,) = coverage([f"items 1-6,8-{_TOTAL - 1} concede: old", *_WHOLE[1:]])

        assert issued.request.inventory.commits[6] in problem

    def test_an_item_in_two_ranges_is_named(
        self, issued: IssuedRequest, coverage: Callable[[list[str]], list[str]]
    ) -> None:
        (problem,) = coverage(["items 3 concede: seen twice", *_WHOLE])

        assert issued.request.inventory.commits[2] in problem

    def test_a_range_cannot_concede_a_file_kept_by_default(self, issued: IssuedRequest) -> None:
        line = f"items 1-{_TOTAL} concede: all old superseded-by: path:README.md"

        with pytest.raises(RejectRefusedError, match=f"item {_TOTAL} .*a line of its own"):
            parse_verdict_reply(_block(issued.request, line, "overall concede"), issued.request)

    def test_a_range_may_keep_such_a_file(self, issued: IssuedRequest) -> None:
        reply = _block(issued.request, f"items 1-{_TOTAL} keep: wanted", "overall keep")

        items, overall = parse_verdict_reply(reply, issued.request)

        assert overall == DECISION_KEEP
        assert len(items) == _TOTAL

    def test_an_answer_about_another_inventory_is_refused(self, issued: IssuedRequest) -> None:
        reply = _block(issued.request, *_WHOLE, listing="0" * 64)

        with pytest.raises(RejectRefusedError, match="inventory"):
            parse_verdict_reply(reply, issued.request)

    def test_a_vote_without_a_file_takes_no_ranges(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        (small,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        header, _, *rest = _block(
            small.request, "items 1-2 concede: old", "overall concede", listing="0"
        ).splitlines()

        with pytest.raises(RejectRefusedError, match="judges nothing"):
            parse_verdict_reply("\n".join([header, *rest]), small.request)


class TestTheRecord:
    def _stopped(
        self, issued: IssuedRequest, store: RejectStore, tmp_path: Path, *lines: str
    ) -> None:
        reply = _block(issued.request, *lines)
        facts = _facts(tmp_path, issued.prompt, reply)
        record_review_stop(store, _stop(reply), facts, now=NOW, lookups=NO_LOOKUPS)

    def test_the_verdict_is_recorded(
        self, issued: IssuedRequest, store: RejectStore, tmp_path: Path
    ) -> None:
        _admit(store, issued.prompt)
        self._stopped(issued, store, tmp_path, *_WHOLE)

        (verdict,) = store.verdicts_named("big")
        assert verdict.overall == DECISION_CONCEDE

    def test_a_reason_for_a_range_is_kept_once(
        self, issued: IssuedRequest, store: RejectStore, tmp_path: Path
    ) -> None:
        _admit(store, issued.prompt)
        self._stopped(issued, store, tmp_path, f"items 1-{_TOTAL} keep: wanted", "overall keep")

        (keep,) = store.keeps()
        assert keep.reasons == ("wanted",)

    def test_a_file_changed_during_the_review_leaves_no_verdict(
        self, issued: IssuedRequest, store: RejectStore, tmp_path: Path
    ) -> None:
        _admit(store, issued.prompt)
        store.listing_path(issued.request.nonce).write_text("1 path README.md\n")
        self._stopped(issued, store, tmp_path, *_WHOLE)

        assert store.verdicts_named("big") == []


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("1", [1]),
        ("1-3,7", [1, 2, 3, 7]),
        ("9-10", [9, 10]),
        ("0", None),
        ("11", None),
        ("3-1", None),
        ("1-99999999999", None),
        ("1,,2", None),
        ("", None),
        ("1 - 2", None),
    ],
)
def test_numbers(spec: str, expected: list[int] | None) -> None:
    assert numbers(spec, 10) == expected
