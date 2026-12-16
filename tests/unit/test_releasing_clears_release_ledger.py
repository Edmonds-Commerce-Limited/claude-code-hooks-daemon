"""The release procedure releases ``release/<v>`` from the active-wip ledger at publish."""

from __future__ import annotations

from pathlib import Path

_RELEASING = Path(__file__).resolve().parents[2] / "CLAUDE" / "development" / "RELEASING.md"
_ADD = "active-wip add release/X.Y.Z"
_CLEAR = "active-wip clear release/X.Y.Z"


def test_the_release_ledgers_the_branch_and_clears_it_after_the_merge() -> None:
    text = _RELEASING.read_text(encoding="utf-8")

    assert _ADD in text
    assert _CLEAR in text
    merge = text.index("gh pr merge <N> --merge --match-head-commit <head_sha>\n```")
    tag = text.index("## Step 14:")
    assert merge < text.index(_CLEAR, merge) < tag


def test_a_failed_clear_never_stops_the_release() -> None:
    text = _RELEASING.read_text(encoding="utf-8")
    after = text[text.index(_CLEAR) :]

    assert "never stops the release" in after[:600]
