"""Tests for the shared MUST_*_BECAUSE escape-hatch reason check (Plan 00484 G2)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.escape_hatch import (
    in_command_hatch_pattern,
    is_acceptable_reason,
    is_short_reason,
)


class TestIsAcceptableReason:
    """A reason must carry content: not empty, not a bare comment closer, not a placeholder."""

    @pytest.mark.parametrize(
        "reason",
        ["", "   ", "-->", " --> ", "*/", "*/ ", '""', "'", "...", "!!"],
    )
    def test_empty_or_closer_only_is_rejected(self, reason: str) -> None:
        assert is_acceptable_reason(reason) is False

    @pytest.mark.parametrize(
        "reason",
        [
            "because",
            "Because.",
            "needed",
            "n/a",
            "N/A",
            "none",
            "reason",
            "explain why",
            "<reason>",
            "tbd",
            "todo",
            "required --> ",
            "needed */",
        ],
    )
    def test_generic_placeholder_is_rejected(self, reason: str) -> None:
        assert is_acceptable_reason(reason) is False

    @pytest.mark.parametrize(
        "reason",
        ["x", "ab", "X.", " a b ", "x -->", "ab */", "1", "q!"],
    )
    def test_one_or_two_character_reason_is_rejected(self, reason: str) -> None:
        """Issue #936: a reason of one or two letters or digits says nothing specific."""
        assert is_acceptable_reason(reason) is False

    @pytest.mark.parametrize("reason", ["CVE", "abc", "a-b-c", "日本語"])
    def test_three_character_reason_is_accepted(self, reason: str) -> None:
        """The floor is three letters or digits; the check cannot judge more than that."""
        assert is_acceptable_reason(reason) is True

    def test_two_unicode_letters_are_refused(self) -> None:
        """Letters are counted by str.isalnum, so a non-ASCII pair is still two."""
        assert is_acceptable_reason("ée") is False


class TestIsShortReason:
    """Refused by the floor alone: callers that must not raise report it instead."""

    @pytest.mark.parametrize("reason", ["x", "CI", "q!", "ab */"])
    def test_short_non_placeholder_is_short(self, reason: str) -> None:
        assert is_short_reason(reason) is True

    @pytest.mark.parametrize("reason", ["", "-->", "na", "ok", "n/a", "todo", "a real reason"])
    def test_empty_placeholder_or_long_is_not_short(self, reason: str) -> None:
        assert is_short_reason(reason) is False

    @pytest.mark.parametrize(
        "reason",
        [
            "verbatim upstream licence text",
            "need to test stash recovery flow",
            "platform mandates squash-only merging",
            "diagnostic sweep -->",
            "generated table */",
        ],
    )
    def test_specific_reason_is_accepted(self, reason: str) -> None:
        assert is_acceptable_reason(reason) is True


class TestInCommandHatchPattern:
    """The compiled pattern captures the quoted reason of one named hatch."""

    def test_captures_double_quoted_reason(self) -> None:
        match = in_command_hatch_pattern("MUST_STASH_BECAUSE").search(
            'MUST_STASH_BECAUSE="a real reason"; git stash'
        )
        assert match is not None
        assert match.group(1) == "a real reason"

    def test_empty_quotes_do_not_match(self) -> None:
        assert (
            in_command_hatch_pattern("MUST_STASH_BECAUSE").search("MUST_STASH_BECAUSE=''") is None
        )
