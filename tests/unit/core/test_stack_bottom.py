"""Plan 00665 C8: the one rule that decides whether a held stack bottom is removable."""

from __future__ import annotations

from claude_code_hooks_daemon.core.stack_bottom import (
    OpenPrState,
    stack_bottom_removable,
    stack_bottom_verdict,
)

_HOLDER = "refs/remotes/origin/child"


class TestStackBottomVerdict:
    """Plan 00656 R1: held by the child's remote branch, unless an open PR names it."""

    def test_held_with_no_open_pull_request_is_removable(self) -> None:
        verdict = stack_bottom_verdict(
            "bottom", held_by=_HOLDER, prs=OpenPrState.known(frozenset({"other"}))
        )
        assert verdict.removable is True
        assert _HOLDER in verdict.reason

    def test_held_with_an_open_pull_request_as_head_is_kept(self) -> None:
        # The head and the base are both names in the set: one set serves both roles.
        verdict = stack_bottom_verdict(
            "bottom", held_by=_HOLDER, prs=OpenPrState.known(frozenset({"bottom"}))
        )
        assert verdict.removable is False
        assert "open pull request" in verdict.reason

    def test_held_with_an_open_pull_request_as_base_is_kept(self) -> None:
        prs = OpenPrState.known(frozenset({"child", "bottom"}))
        assert stack_bottom_removable("bottom", held_by=_HOLDER, prs=prs) is False

    def test_unreadable_pull_request_state_is_kept_with_the_reason(self) -> None:
        verdict = stack_bottom_verdict(
            "bottom", held_by=_HOLDER, prs=OpenPrState.unreadable("gh is not installed")
        )
        assert verdict.removable is False
        assert "gh is not installed" in verdict.reason

    def test_not_held_is_kept(self) -> None:
        verdict = stack_bottom_verdict("bottom", held_by=None, prs=OpenPrState.known(frozenset()))
        assert verdict.removable is False
        assert "not held" in verdict.reason

    def test_a_known_state_with_no_open_pull_requests_removes_a_held_bottom(self) -> None:
        prs = OpenPrState.known(frozenset())
        assert stack_bottom_removable("bottom", held_by=_HOLDER, prs=prs) is True
