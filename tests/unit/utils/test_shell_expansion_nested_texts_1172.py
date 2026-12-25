"""Substitutions nested in quotes are read at every real depth (GitHub #1172)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.shell_expansion import (
    UnresolvableBraceQuotingError,
    iter_shell_brace_words,
)

_JSON = '\'{"a":"b"}\''


def _nested(levels: int, innermost: str) -> str:
    """``innermost`` as the argument of ``levels`` substitutions, each in double quotes."""
    text = innermost
    for level in range(levels):
        text = f'"$(c{level} {text})"'
    return text


@pytest.mark.parametrize("levels", range(1, 9))
def test_json_in_nested_substitutions_is_read(levels: int) -> None:
    words = list(iter_shell_brace_words(f"out={_nested(levels, _JSON)}\ncat x"))
    assert _JSON in words


@pytest.mark.parametrize("levels", range(1, 9))
def test_a_group_at_the_innermost_level_is_reported(levels: int) -> None:
    words = list(iter_shell_brace_words(f"out={_nested(levels, 'cat .p-{a,b}')}"))
    assert ".p-{a,b}" in words


@pytest.mark.parametrize("levels", range(1, 9))
def test_a_group_behind_the_nesting_is_reported(levels: int) -> None:
    words = list(iter_shell_brace_words(f"out={_nested(levels, _JSON)}\ncat .p-{{a,b}}"))
    assert ".p-{a,b}" in words


@pytest.mark.parametrize("levels", range(1, 6))
def test_a_substitution_in_a_here_document_is_read(levels: int) -> None:
    text = f"cat <<EOF\nit's $(cat {_nested(levels, 'cat .p-{a,b}')})\nEOF\n"
    assert ".p-{a,b}" in list(iter_shell_brace_words(text))


def test_nesting_past_the_bound_is_still_refused() -> None:
    with pytest.raises(UnresolvableBraceQuotingError):
        list(iter_shell_brace_words(f"out={_nested(20, _JSON)}"))


def test_the_work_grows_with_the_text_and_not_with_its_doubling() -> None:
    """Two lengths are compared, so a loaded machine changes both."""

    def cost(count: int) -> float:
        text = " ".join(f"x{n}={_nested(6, _JSON)}" for n in range(count))
        started = time.process_time()
        list(iter_shell_brace_words(text))
        return time.process_time() - started

    cost(5)
    assert cost(160) < max(cost(20), 0.001) * 40
