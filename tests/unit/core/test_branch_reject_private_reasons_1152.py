"""The reasons for a branch removal are checked before the tracked ledger holds them (GitHub #1152).

The ledger is written by the daemon, so no Write or Edit check sees it. The reasons are
checked when the vote is requested, while they can still be reworded. A request stored
without that check has its reasons left out of the ledger line, with the cause.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.core import branch_removal_request as removal
from claude_code_hooks_daemon.core.branch_reject import (
    RejectError,
    RejectRefusedError,
    RejectRequest,
    RejectStore,
    issue_requests,
    record_removal,
)
from tests.unit.core.test_branch_reject import REASONS, _issue, config, repo, store
from tests.unit.core.test_branch_reject_decider import _approve, _route

__all__ = ["config", "repo", "store"]

_PRIVATE = "see TICKET-77"
_FINDING = "matches the sensitive-content pattern `ticket`"


def _scan(text: str) -> str | None:
    return _FINDING if "TICKET-" in text else None


class TestTheRequest:
    def test_private_reasons_are_refused_before_anything_is_stored(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = replace(_route(repo, store, config), scan_text=_scan)
        with pytest.raises(RejectRefusedError, match="reword") as refused:
            issue_requests(repo, "feat", route, reasons=_PRIVATE)
        assert _FINDING in str(refused.value)
        assert _PRIVATE not in str(refused.value)
        assert list(store.requests()) == []

    def test_clean_reasons_are_filed(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = replace(_route(repo, store, config), scan_text=_scan)
        assert issue_requests(repo, "feat", route, reasons=REASONS)


class TestTheLedger:
    def test_reasons_stored_unchecked_are_left_out_with_the_cause(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store)
        route = _route(repo, store, config)
        private = replace(route, scan_text=lambda text: _FINDING if text == REASONS else None)
        line = record_removal(_approve(repo, private), private)
        assert REASONS not in line.reasons
        assert _FINDING in line.reasons

    def test_clean_reasons_are_kept(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store)
        route = replace(_route(repo, store, config), scan_text=_scan)
        assert record_removal(_approve(repo, route), route).reasons == REASONS


class TestTheProjectsOwnRules:
    def _configure(self, repo: Path, text: str) -> None:
        path = repo / ".claude" / "hooks-daemon.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)

    def test_the_route_scans_with_the_configured_patterns(self, repo: Path) -> None:
        self._configure(
            repo,
            'version: "1.0"\n'
            "handlers:\n"
            "  pre_tool_use:\n"
            "    sensitive_content:\n"
            "      enabled: true\n"
            "      options:\n"
            "        public_patterns:\n"
            "          - name: ticket\n"
            "            pattern: 'TICKET-[0-9]+'\n"
            "            description: a private ticket\n",
        )
        route, _why = removal.reject_route(repo, BranchesConfig(), "main")
        assert route is not None and route.scan_text is not None
        assert _FINDING in (route.scan_text(_PRIVATE) or "")
        assert route.scan_text("superseded") is None

    def test_a_config_that_cannot_be_read_is_a_finding(self, repo: Path) -> None:
        self._configure(repo, "handlers: [\n")
        route, _why = removal.reject_route(repo, BranchesConfig(), "main")
        assert route is not None and route.scan_text is not None
        assert "could not be checked" in (route.scan_text("superseded") or "")


def test_a_record_of_another_format_names_both_versions(repo: Path, store: RejectStore) -> None:
    """GitHub #895: the store may belong to a repository with another daemon version."""
    verdict = _issue(repo, store)
    request = store.read_request(verdict.nonce)
    assert request is not None
    with pytest.raises(RejectError, match=r"format 2\b.*reads format 1\b"):
        RejectRequest.from_dict({**request.to_dict(), "schema": 2})
