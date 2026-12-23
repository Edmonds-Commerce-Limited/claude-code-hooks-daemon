"""Tests for the capped name list shared by the chain and the hygiene line."""

from __future__ import annotations

from claude_code_hooks_daemon.utils.name_preview import capped_names


class TestCappedNames:
    def test_at_or_under_the_cap_lists_every_name(self) -> None:
        assert capped_names(["a", "b"], 5) == "a, b"
        assert capped_names(["a", "b", "c", "d", "e"], 5) == "a, b, c, d, e"

    def test_over_the_cap_shows_the_first_then_plus_n_more(self) -> None:
        names = [f"n{i}" for i in range(8)]
        assert capped_names(names, 5) == "n0, n1, n2, n3, n4, +3 more"

    def test_empty_is_empty(self) -> None:
        assert capped_names([], 5) == ""
