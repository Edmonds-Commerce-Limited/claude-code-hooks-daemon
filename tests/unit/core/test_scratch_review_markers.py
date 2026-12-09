"""The scratch-sweep review markers: the light names the hook handlers match on (issue #608)."""

from __future__ import annotations

from claude_code_hooks_daemon.core.scratch_review_markers import (
    PROMPT_MARKER,
    REVIEWER_AGENT_TYPE,
    is_scratch_review_dispatch,
    prompt_nonce,
)

_NONCE = "0123456789abcdef0123456789abcdef"


class TestPromptNonce:
    def test_a_well_formed_first_line_yields_its_nonce(self) -> None:
        assert prompt_nonce(f"{PROMPT_MARKER}{_NONCE}\nbody") == _NONCE

    def test_a_marker_later_in_the_prompt_is_not_a_nonce(self) -> None:
        assert prompt_nonce(f"hello\n{PROMPT_MARKER}{_NONCE}") is None

    def test_a_short_nonce_is_refused(self) -> None:
        assert prompt_nonce(f"{PROMPT_MARKER}abc") is None

    def test_trailing_text_on_the_first_line_is_refused(self) -> None:
        assert prompt_nonce(f"{PROMPT_MARKER}{_NONCE} extra") is None


class TestIsScratchReviewDispatch:
    def test_the_reviewer_type_with_any_prompt_matches(self) -> None:
        assert is_scratch_review_dispatch(REVIEWER_AGENT_TYPE, "anything")

    def test_a_review_prompt_under_any_type_matches(self) -> None:
        assert is_scratch_review_dispatch("general-purpose", f"{PROMPT_MARKER}{_NONCE}")

    def test_another_agent_quoting_the_marker_mid_prompt_does_not_match(self) -> None:
        assert not is_scratch_review_dispatch("general-purpose", f"what is {PROMPT_MARKER}?")
