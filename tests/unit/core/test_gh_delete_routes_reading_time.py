"""The readers of an ``xargs`` and of a sent message take a long text in time (GitHub #757)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    _MOST_SUBSTITUTIONS,
    _MOST_XARGS,
    _without_sent_prose,
    _xargs_may_run_gh,
)
from tests.load_scaling import scaled_cpu_seconds

#: More text than any command a person writes; a reader that starts over at each word needs minutes.
_REPEATS = 4000
_CPU_SECONDS = 5.0
_LIST = "gh run list; "


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "text",
    [
        _LIST + "xargs ls " * _REPEATS + "(",
        _LIST + "xargs ls " + "a " * (4 * _REPEATS) + "(",
        _LIST + "ls | xargs cat " + "| cat a " * _REPEATS + "(",
        _LIST + "ls | xargs cat " + "| sort -u " * _REPEATS + "(",
        _LIST + "ls | xargs cat" + " " * (4 * _REPEATS) + "(",
    ],
    ids=["many-calls", "many-arguments", "many-stages", "many-sorts", "many-blanks"],
)
def test_a_long_command_that_may_hand_on_is_judged_in_time(text: str) -> None:
    before = time.process_time()
    assert _xargs_may_run_gh(text)
    assert time.process_time() - before < scaled_cpu_seconds(_CPU_SECONDS)


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "body",
    ["$(a 'b' " * _REPEATS, "$(a " + "'$(' " * _REPEATS, "$(a '\"" * _REPEATS],
    ids=["never-closed", "openers-in-quotes", "mixed-quotes"],
)
def test_a_long_message_is_read_in_time(body: str) -> None:
    command = f"teamchat say --team t <<EOF\n{body}\nEOF"
    before = time.process_time()
    assert _without_sent_prose(command) == command
    assert time.process_time() - before < scaled_cpu_seconds(_CPU_SECONDS)


def test_up_to_the_limit_each_call_is_read() -> None:
    call = "ls d | xargs cat; "
    assert not _xargs_may_run_gh(_LIST + call * _MOST_XARGS)
    assert _xargs_may_run_gh(_LIST + call * (_MOST_XARGS + 1))


def test_up_to_the_limit_each_substitution_is_read() -> None:
    def sent(count: int) -> str:
        return f"teamchat say --team t <<EOF\n{'text $(date) ' * count}\nEOF"

    assert "text" not in _without_sent_prose(sent(_MOST_SUBSTITUTIONS))
    assert _without_sent_prose(sent(_MOST_SUBSTITUTIONS + 1)) == sent(_MOST_SUBSTITUTIONS + 1)
