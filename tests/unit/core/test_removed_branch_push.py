"""A push that brings a voted-out branch back says so (GitHub #828)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.branch_reject import SCHEMA_VERSION
from claude_code_hooks_daemon.core.removed_branch_push import returned_branch_notes

_TIP = "a" * 40
_OTHER = "b" * 40
_NONE = "0" * 40


def _record(**changes: Any) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "branch": "old",
        "tip": _TIP,
        "default_sha": _OTHER,
        "verdict_ids": ["v1"],
        "reviewer_agent_ids": ["r1"],
        "reviewer_models": ["m"],
        "reply_sha256s": ["s"],
        "removed_at": 1_790_000_000.0,
        "remote": "origin",
        "reasons": "superseded by the rewrite",
        **changes,
    }


def _ledger(root: Path, *records: dict[str, Any]) -> Path:
    path = root / "ledger.jsonl"
    path.write_text("".join(f"{json.dumps(record)}\n" for record in records))
    return path


def _push(name: str = "old", tip: str = _TIP, had: str = _NONE) -> str:
    return f"refs/heads/{name} {tip} refs/heads/{name} {had}"


def test_a_removed_branch_that_comes_back_is_named(tmp_path: Path) -> None:
    (note,) = returned_branch_notes([_push()], _ledger(tmp_path, _record()))
    assert "`old`" in note
    assert "2026-09-21" in note
    assert "superseded by the rewrite" in note


def test_the_remote_may_have_another_name_in_this_clone(tmp_path: Path) -> None:
    assert returned_branch_notes([_push()], _ledger(tmp_path, _record(remote="upstream")))


@pytest.mark.parametrize(
    "line",
    [
        _push(name="new"),
        _push(tip=_OTHER),
        _push(had=_OTHER),
        f"(delete) {_NONE} refs/heads/old {_TIP}",
        f"refs/tags/old {_TIP} refs/tags/old {_NONE}",
        "not a line",
    ],
)
def test_any_other_push_is_quiet(tmp_path: Path, line: str) -> None:
    assert returned_branch_notes([line], _ledger(tmp_path, _record())) == ()


def test_a_removed_local_branch_was_never_voted_off_a_remote(tmp_path: Path) -> None:
    record = _record()
    del record["remote"]
    assert returned_branch_notes([_push()], _ledger(tmp_path, record)) == ()


def test_the_last_removal_is_the_one_named(tmp_path: Path) -> None:
    later = _record(removed_at=1_795_000_000.0, verdict_ids=["v2"], reasons="gone twice")
    (note,) = returned_branch_notes([_push()], _ledger(tmp_path, later, _record()))
    assert "gone twice" in note


def test_no_ledger_and_a_damaged_one_never_stop_a_push(tmp_path: Path) -> None:
    assert returned_branch_notes([_push()], tmp_path / "none.jsonl") == ()
    damaged = tmp_path / "damaged.jsonl"
    damaged.write_text("{\n")
    (note,) = returned_branch_notes([_push()], damaged)
    assert "could not be read" in note
