"""The dependency-free token estimate (Plan 00644, design section 9)."""

from __future__ import annotations

from claude_code_hooks_daemon.utils.token_estimate import CHARS_PER_TOKEN_ESTIMATE, estimate_tokens


def test_the_ratio_is_the_measured_one() -> None:
    assert CHARS_PER_TOKEN_ESTIMATE == 3.6


def test_characters_divide_by_the_ratio() -> None:
    assert estimate_tokens("x" * 36) == 10


def test_a_partial_token_rounds_up() -> None:
    assert estimate_tokens("x" * 37) == 11


def test_empty_text_is_no_tokens() -> None:
    assert estimate_tokens("") == 0
