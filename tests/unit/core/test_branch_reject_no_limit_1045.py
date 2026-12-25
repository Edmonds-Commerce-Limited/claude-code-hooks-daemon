"""Agreed removals wait for no window unless the project asks for one (GitHub #1045)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    RejectStore,
    append_ledger,
    build_digest,
)
from tests.unit.core.test_branch_reject import NOW, _ledger_line, repo, store
from tests.unit.core.test_branch_reject_delete import (
    HOUR,
    _branch_exists,
    _delete,
    _issue,
    _route,
)

_ = (repo, store)
_MANY = 60


@pytest.fixture
def config() -> BranchRejectConfig:
    """What a project gets that sets nothing."""
    return BranchRejectConfig()


def test_there_is_no_limit_by_default(config: BranchRejectConfig) -> None:
    assert config.refuse_after is None


def test_null_turns_a_limit_off_by_name() -> None:
    assert BranchRejectConfig.model_validate({"refuse_after": None}).refuse_after is None


def test_a_limit_can_still_be_asked_for() -> None:
    assert BranchRejectConfig(refuse_after=10).refuse_after == 10
    with pytest.raises(ValidationError, match="refuse_after"):
        BranchRejectConfig(refuse_after=0)


def test_an_agreed_removal_goes_ahead_after_any_number_of_others(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    route = _route(repo, store, config)
    for _ in range(_MANY):
        append_ledger(route.ledger_path, _ledger_line(branch="old", removed_at=NOW - HOUR))
    _issue(repo, store)
    assert _delete(repo, route).deleted == ("feat",)
    assert not _branch_exists(repo)


def test_a_removal_an_earlier_limit_put_off_goes_ahead(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    limited = _route(repo, store, BranchRejectConfig(refuse_after=1))
    append_ledger(limited.ledger_path, _ledger_line(branch="old", removed_at=NOW - HOUR))
    _issue(repo, store)
    assert _delete(repo, limited).deleted == ()
    assert _branch_exists(repo)
    assert _delete(repo, _route(repo, store, config)).deleted == ("feat",)
    assert not _branch_exists(repo)


def test_the_digest_counts_the_removals_and_says_none_waits(
    tmp_path: Path, config: BranchRejectConfig
) -> None:
    ledger = tmp_path / config.ledger_path
    for index in range(_MANY):
        append_ledger(ledger, _ledger_line(f"b{index}"))
    digest = build_digest(ledger, RejectStore(tmp_path / "state"), now=NOW, config=config)
    assert digest.removals_in_window == _MANY
    assert digest.deferring is False
