"""The blocking-response debug log must never leak a secret term.

Plan 00201 closed four leak vectors — payload capture, the router's PreToolUse
dump, the front controller's error log, and transcript archives. A fifth
survived: ``HooksDaemon._handle_client`` logs the FULL serialised response at
DEBUG whenever it contains ``deny``/``block``/``permissionDecision``.

That response is not safe by construction. ``sensitive_content`` deliberately
keeps the matched term out of its own deny reason — but every OTHER blocking
handler quotes the offending content back to the user so the block is
actionable: ``error_hiding_blocker`` and ``security_antipattern`` both echo the
matched line. A secret pasted into a Write that one of those denies therefore
reached the daemon log verbatim.

Found by re-reading the log sites after a teammate reported an employer
identifier surfacing in a DEBUG line and classified it out of scope for the
handler. It was out of scope for the handler and squarely in scope for the
redaction pass.
"""

from __future__ import annotations

import json
import random
import re
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.daemon import server as server_module
from claude_code_hooks_daemon.utils import secret_redaction as sr

REDACTION_TERM = "zzqx-nonsense-term"


class TestIsBlockingResponse:
    """Which responses count as blocking — decided structurally, not by substring.

    The original test was ``"deny" in response_json or "block" in response_json
    or "permissionDecision" in response_json`` against the SERIALISED response.
    That matches any response whose text happens to contain those letters, and
    the status line does: `🛡️ 1 blocks`. Every status render was therefore
    written to the log labelled "BLOCKING RESPONSE" — which is how an account
    name ended up in a log about blocking decisions in the first place.

    Each event type states its decision in a different place (Claude Code's
    contract, mirrored in ``core/response_schemas.py``), so all three are read
    explicitly.
    """

    def test_pre_tool_use_deny_is_blocking(self) -> None:
        assert server_module.is_blocking_response(
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}
        )

    def test_pre_tool_use_ask_is_blocking(self) -> None:
        """`ask` interrupts the user exactly as `deny` does."""
        assert server_module.is_blocking_response(
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}
        )

    def test_pre_tool_use_allow_is_not_blocking(self) -> None:
        assert not server_module.is_blocking_response(
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}
        )

    def test_top_level_block_decision_is_blocking(self) -> None:
        """PostToolUse / Stop / SubagentStop / UserPromptSubmit shape."""
        assert server_module.is_blocking_response({"decision": "block", "reason": "no"})

    def test_permission_request_nested_behavior_is_blocking(self) -> None:
        assert server_module.is_blocking_response(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PermissionRequest",
                    "decision": {"behavior": "deny"},
                }
            }
        )

    def test_permission_request_allow_behavior_is_not_blocking(self) -> None:
        assert not server_module.is_blocking_response(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PermissionRequest",
                    "decision": {"behavior": "allow"},
                }
            }
        )

    def test_status_line_containing_the_word_blocks_is_not_blocking(self) -> None:
        """THE regression. This exact shape put an account name in the log.

        The status line reports how many handlers are blocking, so its rendered
        text contains "blocks" on every render — roughly three times a second.
        """
        status = {"text": "🤖 Opus 5 | 📁 my-repo | 🛡️ 1 blocks | 👤 someone"}

        assert not server_module.is_blocking_response(status)

    def test_advisory_context_mentioning_deny_is_not_blocking(self) -> None:
        """Handler guidance routinely explains what gets DENIED. That is prose."""
        assert not server_module.is_blocking_response(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "This handler will deny a git reset and block a stash.",
                }
            }
        )

    def test_empty_response_is_not_blocking(self) -> None:
        assert not server_module.is_blocking_response({})

    def test_malformed_shapes_do_not_raise(self) -> None:
        """A log predicate must never be able to break dispatch."""
        for malformed in (
            {"hookSpecificOutput": "not-a-dict"},
            {"hookSpecificOutput": {"decision": "not-a-dict"}},
            {"decision": {"unexpected": "shape"}},
            {"decision": None},
        ):
            assert not server_module.is_blocking_response(malformed)


def test_secret_term_is_redacted_from_the_blocking_response_log() -> None:
    response = {
        "hookSpecificOutput": {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"matched line: password = '{REDACTION_TERM}'",
        }
    }
    response_json = json.dumps(response)

    with patch.object(server_module, "get_active_secret_terms", return_value=(REDACTION_TERM,)):
        logged = server_module.redacted_blocking_response(response_json)

    assert REDACTION_TERM not in logged
    assert "permissionDecision" in logged, "redaction must not destroy the diagnostic"


def test_clean_response_is_logged_unchanged_when_no_terms_configured() -> None:
    """No secret list -> behaviour is exactly as before (backward compatible)."""
    response_json = json.dumps({"decision": "block", "reason": "plain reason"})

    with patch.object(server_module, "get_active_secret_terms", return_value=()):
        logged = server_module.redacted_blocking_response(response_json)

    assert "plain reason" in logged


def test_response_is_truncated_to_the_log_limit() -> None:
    response_json = "x" * (server_module.BLOCKING_RESPONSE_LOG_CHARS + 500)

    with patch.object(server_module, "get_active_secret_terms", return_value=()):
        logged = server_module.redacted_blocking_response(response_json)

    assert len(logged) == server_module.BLOCKING_RESPONSE_LOG_CHARS


def test_redaction_is_skipped_when_debug_logging_is_off() -> None:
    """The cost must not be paid for a record that is then discarded.

    ``logger.debug(fmt, expensive(x))`` evaluates ``expensive(x)`` eagerly --
    logging only skips FORMATTING, not argument evaluation. Measured at ~0.97ms
    per call on an 8KB response with 12 terms configured, against a daemon-side
    dispatch budget of ~1.8ms, so an unguarded call would have added ~50% to
    every deny/block response at INFO level for a log line nobody would read.
    """
    with patch.object(server_module, "get_active_secret_terms") as terms:
        server_module.log_blocking_response(json.dumps({"decision": "block"}), debug_enabled=False)

    terms.assert_not_called()


def test_redaction_runs_when_debug_logging_is_on() -> None:
    with patch.object(
        server_module, "get_active_secret_terms", return_value=(REDACTION_TERM,)
    ) as terms:
        server_module.log_blocking_response(
            json.dumps({"decision": "block", "reason": REDACTION_TERM}), debug_enabled=True
        )

    terms.assert_called_once()


def test_only_a_bounded_window_is_redacted() -> None:
    """Cost must not scale with response size.

    Redaction is linear in length -- measured at 0.94ms for 8KB, 8.2ms for
    64KB and 30ms for 256KB with 12 terms. A SessionStart response carrying the
    full resident guidance sits in that top bracket, and the first version of
    this helper redacted ALL of it in order to log the first 1000 characters.

    Asserted as a property of the call rather than as a stopwatch: a timing
    test would be flaky, but "never hand redact_text more than the window"
    is exact.
    """
    huge = "x" * 500_000
    longest = "a" * 40
    terms = (REDACTION_TERM, longest)
    expected_window = server_module.BLOCKING_RESPONSE_LOG_CHARS + len(longest)

    with patch.object(server_module, "get_active_secret_terms", return_value=terms):
        with patch.object(
            server_module, "redaction_index_map", side_effect=lambda text, _: list(range(len(text)))
        ) as spy:
            server_module.redacted_blocking_response(huge)

    (passed_text, _), _ = spy.call_args
    assert len(passed_text) == expected_window, (
        f"redact_text received {len(passed_text):,} chars; the window is "
        f"{expected_window:,}. Redacting the whole response to log 1000 chars "
        "reintroduces a cost linear in response size."
    )


def test_redaction_happens_before_truncation() -> None:
    """A term straddling the cut must not leave a readable prefix behind.

    Truncating first and redacting the window would let the head of a secret
    sitting on the boundary survive — half a credential in a log is still a
    credential in a log.
    """
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    # Place the term so it starts just inside the window and ends outside it.
    padding = "x" * (limit - (len(REDACTION_TERM) // 2))
    response_json = padding + REDACTION_TERM + "tail"

    with patch.object(server_module, "get_active_secret_terms", return_value=(REDACTION_TERM,)):
        logged = server_module.redacted_blocking_response(response_json)

    assert REDACTION_TERM[: len(REDACTION_TERM) // 2] not in logged


def _boundary_response(offset: int, term: str) -> str:
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    return "x" * (limit - offset) + term + "tail" + term


@pytest.mark.parametrize("terms", [(), ("alpha",), ("abc", "bcd"), ("ALPHA", "alp"), ("a",)])
@pytest.mark.parametrize(
    "response",
    [
        "",
        "alpha Alpha ALPHA abcd alpha",
        _boundary_response(0, "alpha"),
        _boundary_response(2, "alpha"),
        _boundary_response(5, "alpha"),
        "a" * 3000,
    ],
)
def test_logged_response_starts_the_whole_redacted_response(
    response: str, terms: tuple[str, ...]
) -> None:
    """The log holds no term, stays within the limit, and matches the full redaction.

    When no term is longer than the placeholder the log is exactly the fully
    redacted response cut at the limit. Otherwise the log may hide more than
    the full redaction near the limit, never less.
    """
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    whole = sr.redact_text(response, terms)

    with patch.object(server_module, "get_active_secret_terms", return_value=terms):
        logged = server_module.redacted_blocking_response(response)

    _assert_no_term_emitted(logged, terms, response)
    assert len(logged) <= limit
    if not any(len(t) > len(sr.REDACTED_PLACEHOLDER) for t in terms):
        assert logged == whole[:limit]


def _assert_no_term_emitted(logged: str, terms: tuple[str, ...], response: str) -> None:
    """No term survives in the response text the log emits.

    The log must follow, character by character, the redaction of the whole
    response or of a prefix of it whose redaction is at least as long as the
    log (the server redacts a window, which can hide more than the whole
    redaction near the limit).
    Each position is then either a response character that redaction keeps, or
    a placeholder character it put there. A log that kept a term the redaction
    removes fails this structural check. Only those placeholder positions are
    then masked before the terms are checked, so the text of the placeholder
    itself never hides a term (for example one holding the placeholder plus more).

    Not covered here: a term that occurs inside the placeholder text, which no
    log can tell apart from it, and how the log ENDS (a term's start left at
    the cut). The end is checked by test_a_long_term_is_redacted_whole and
    test_random_responses_never_end_inside_a_term.
    """
    for size in range(len(response), -1, -1):
        shown = _shown_text(logged, terms, response[:size])
        if shown is not None:
            break
    else:
        raise AssertionError(("the log follows no redaction of the response", logged))
    for term in (t for t in terms if t and not _in_placeholder(t)):
        assert sr.redact_text(shown, (term,)) == shown, ("a term survives", term, logged)


def _shown_text(logged: str, terms: tuple[str, ...], text: str) -> str | None:
    """``logged`` with the placeholders ``redact_text(text, terms)`` emits masked, or None.

    None when ``logged`` is not a prefix of that redaction.
    """
    source = text + sr.REDACTED_PLACEHOLDER
    index_map = sr.redaction_index_map(text, terms)
    if len(logged) > len(index_map):
        return None
    shown = []
    for position, char in enumerate(logged):
        index = index_map[position]
        if char != source[index]:
            return None
        shown.append("\x00" if index >= len(text) else char)
    return "".join(shown)


_PLACEHOLDER_TERM = sr.REDACTED_PLACEHOLDER + "zq7"
_PLACEHOLDER_TERM_RESPONSE = "head " + _PLACEHOLDER_TERM + " tail"


def test_the_helper_rejects_a_log_that_follows_no_redaction() -> None:
    """A made-up log that kept a term the redaction removes is not a prefix of any redaction."""
    with pytest.raises(AssertionError, match="follows no redaction"):
        _assert_no_term_emitted(
            _PLACEHOLDER_TERM_RESPONSE, (_PLACEHOLDER_TERM,), _PLACEHOLDER_TERM_RESPONSE
        )


def test_the_helper_checks_a_term_that_contains_the_whole_placeholder() -> None:
    """GitHub #979: masking every placeholder TEXT hid a term holding it plus more.

    The index map is made to keep every character, as a broken redaction would,
    so the log follows it and only the term check can catch the term. Masking
    the placeholder text instead of the emitted positions would hide it.
    """

    def keeps_everything(text: str, terms: tuple[str, ...]) -> list[int]:
        return list(range(len(text)))

    with (
        patch.object(sr, "redaction_index_map", keeps_everything),
        pytest.raises(AssertionError, match="a term survives"),
    ):
        _assert_no_term_emitted(
            _PLACEHOLDER_TERM_RESPONSE, (_PLACEHOLDER_TERM,), _PLACEHOLDER_TERM_RESPONSE
        )


def test_the_helper_names_the_tests_that_cover_the_end_of_the_log() -> None:
    """GitHub #979: the helper states what it leaves to other tests, by name."""
    doc = _assert_no_term_emitted.__doc__ or ""
    for covering in (
        test_a_long_term_is_redacted_whole,
        test_random_responses_never_end_inside_a_term,
    ):
        assert covering.__name__ in doc


def test_a_log_that_hides_more_than_the_full_redaction_still_holds_no_term() -> None:
    """Two overlapping long terms near the limit: the log may hide extra text, never a term."""
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    long_term = "Y" * 50
    joined_term = "a" + "z" * 10 + "Y" * 5
    response = "x" * (limit - 1) + "a" + "z" * 10 + long_term + "tail"
    terms = (long_term, joined_term)

    with patch.object(server_module, "get_active_secret_terms", return_value=terms):
        logged = server_module.redacted_blocking_response(response)

    _assert_no_term_emitted(logged, terms, response)
    assert len(logged) <= limit


def test_a_long_term_is_redacted_whole() -> None:
    """A term longer than the placeholder is redacted whole wherever it falls."""
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    term = "q" * 10 + "abcdefghij" * 4
    response = term + "x" * (limit + 30 - len(term)) + term + "tail"

    with patch.object(server_module, "get_active_secret_terms", return_value=(term,)):
        logged = server_module.redacted_blocking_response(response)

    assert not any(logged.endswith(term[:k]) for k in range(4, len(term) + 1))
    assert term not in logged


_ALPHABET = "abcdefghi-_/.\u00df\u0130\u0131\u212a[]"
_FILLER = "x "
_SEED = 20261220
_CASES = 400


def _random_case(rng: random.Random) -> tuple[str, tuple[str, ...]]:
    """A response with terms overlaid at non-overlapping positions near the cut."""
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    terms = tuple(
        "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(1, 60)))
        for _ in range(rng.randint(1, 4))
    ) + ("",) * rng.randint(0, 1)
    chars = [rng.choice(_FILLER) for _ in range(limit + 150)]
    occupied = [False] * len(chars)
    for _ in range(rng.randint(1, 6)):
        term = rng.choice(terms)
        if not term:
            continue
        start = rng.choice((rng.randint(0, 40), rng.randint(limit - 70, limit + 90)))
        end = start + len(term)
        if end > len(chars) or any(occupied[max(start - 1, 0) : end + 1]):
            continue
        chars[start:end] = term
        occupied[start:end] = [True] * len(term)
    return "".join(chars), terms


def _in_placeholder(fragment: str) -> bool:
    return fragment.lower() in sr.REDACTED_PLACEHOLDER.lower()


def test_random_responses_never_end_inside_a_term() -> None:
    """Seeded cases: no term, and no 4+ character start of one, ends the log."""
    rng = random.Random(_SEED)
    limit = server_module.BLOCKING_RESPONSE_LOG_CHARS
    for _ in range(_CASES):
        response, terms = _random_case(rng)
        with patch.object(server_module, "get_active_secret_terms", return_value=terms):
            logged = server_module.redacted_blocking_response(response)

        assert len(logged) <= limit
        for term in (t for t in terms if t and not _in_placeholder(t)):
            assert re.search(re.escape(term), logged, re.IGNORECASE) is None, (terms, response)
            for k in range(4, len(term) + 1):
                start = term[:k]
                if _in_placeholder(start):
                    continue
                assert re.search(re.escape(start) + r"\Z", logged, re.IGNORECASE) is None, (
                    terms,
                    response,
                )
