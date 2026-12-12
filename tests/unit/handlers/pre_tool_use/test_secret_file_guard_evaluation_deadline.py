"""The recursive-read evaluation runs against one deadline: past it the command is denied.

Exceeding it is a deny with a rephrase hint, never an allow and never a run past
the hook's own timeout. Synthetic fixtures only (see
``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _REPHRASE,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import recursive_search
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = project

#: Well under the hook's own timeout: a judgement past it would be cut off by the relay.
_HOOK_BUDGET_SECONDS = 5.0
#: How far a step that stands in for slow work moves the clock: past every deadline.
_SLOW_STEP_SECONDS = 60.0


def _timed(command: str, root: Path) -> tuple[Decision, float]:
    started = time.monotonic()
    decision, _reason = _judge(command, root)
    return decision, time.monotonic() - started


#: `"$@"` runs the handed words from the first one: 5,000 inert words are no reader.
_MANY_INERT_WORDS = " ".join(["a"] * 5_000)


@pytest.mark.parametrize(
    "command",
    [
        f"bash -c 'echo $1' _ {_MANY_INERT_WORDS}",
        f"bash -c 'echo \"$@\"' _ {_MANY_INERT_WORDS}",
        "bash -c 'echo \"$@\"' _ " + " ".join(f"f{n}" for n in range(5_000)),
    ],
)
def test_many_handed_words_with_no_reader_are_judged_quickly_and_allowed(
    project: Path, command: str
) -> None:
    decision, took = _timed(command, project)
    assert decision == Decision.ALLOW
    assert took < _HOOK_BUDGET_SECONDS


@pytest.mark.parametrize(
    "command",
    [
        f"bash -c '\"$@\"' _ grep -R foo x {_MANY_INERT_WORDS}",
        f"bash -c 'eval \"$1\"' _ 'grep -R foo x' {_MANY_INERT_WORDS}",
        f"bash -c 'for w; do eval \"$w\"; done' _ {_MANY_INERT_WORDS} 'grep -R foo x'",
    ],
)
def test_a_reader_among_many_handed_words_is_denied_quickly(project: Path, command: str) -> None:
    decision, took = _timed(command, project)
    assert decision == Decision.DENY
    assert took < _HOOK_BUDGET_SECONDS


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'shift; \"$@\"' _ a grep -R foo x",
        "bash -c '\"${@:2}\"' _ a grep -R foo x",
        "bash -c '$2 $3 $4 $5' _ a grep -R foo x",
        "bash -c 'shift; \"$@\"' _ " + " ".join(["a"] * 300),
    ],
)
def test_a_body_that_may_shift_its_handed_words_is_judged_from_every_position(
    project: Path, command: str
) -> None:
    decision, took = _timed(command, project)
    assert decision == Decision.DENY
    assert took < _HOOK_BUDGET_SECONDS


@pytest.mark.parametrize(
    "command",
    [
        f"CDPATH=a {_CD} s; " * 100 + "cat *",
        f"CDPATH=a {_CD} s; " * 500 + "cat *",
        "CDPATH=a; " + f"{_CD} s; " * 200 + "cat *",
    ],
)
def test_long_cdpath_chains_are_judged_quickly_and_denied(project: Path, command: str) -> None:
    decision, took = _timed(command, project)
    assert decision == Decision.DENY
    assert took < _HOOK_BUDGET_SECONDS


#: About 100 KB of the characters that open quotes, substitutions, groups and escapes.
_ADVERSARIAL = ("\"'$({\\" * 20_000)[:100_000]


@pytest.mark.parametrize(
    "command",
    [
        _ADVERSARIAL,
        f"echo {_ADVERSARIAL} | bash",
        f"bash -c {_ADVERSARIAL}",
        f"bash <<< {_ADVERSARIAL}",
        f"diff <({_ADVERSARIAL}) o",
        f"{_CD} {_ADVERSARIAL} && grep -R foo .",
    ],
)
def test_adversarial_length_input_is_judged_within_the_hook_budget(
    project: Path, command: str
) -> None:
    _decision, took = _timed(command, project)
    assert took < _HOOK_BUDGET_SECONDS


#: Shapes that made one parse step retry from every position: a whitespace run before
#: the segment's end, one root per ANSI-C word, a group per word read back to its head.
_SUPERLINEAR_SHAPES = [
    "grep -R x a" + " " * 50_000 + "a",
    "grep -R foo " + " ".join(f"$'a{n}'" for n in range(12_500)),
    "source " + "<(a) " * 20_000,
    "{ " * 50_000 + "grep -R foo src",
    "f(){ " * 20_000 + "grep -R foo src",
]


@pytest.mark.parametrize("command", _SUPERLINEAR_SHAPES)
def test_no_parse_step_retries_from_every_position(command: str) -> None:
    started = time.monotonic()
    try:
        recursive_search.search_reads(command, "/")
    except recursive_search.UncertainReadRootError:
        # Running out of time is a deny: the bound under test is how long that takes.
        pass
    assert time.monotonic() - started < _HOOK_BUDGET_SECONDS


#: Each step that can spend the evaluation's time, and an everyday command that reaches it.
_SLOW_STEPS: list[tuple[Any, str, str]] = [
    (recursive_search, "search_reads", "grep -R foo src"),
    (recursive_search, "protected_reached", "grep -R foo src"),
    (recursive_search, "reached_through_links", "grep -R foo a"),
    (sfm, "effective_cwds", f"{_CD} src && grep -R foo ."),
    (sfm, "find_protected_mention_detail", "grep -R foo src"),
]


@pytest.mark.parametrize(
    ("owner", "name", "command"), _SLOW_STEPS, ids=[step[1] for step in _SLOW_STEPS]
)
def test_an_evaluation_that_runs_past_the_deadline_denies_wherever_the_time_went(
    project: Path, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
    real_clock = time.monotonic
    skew = [0.0]
    calls = [0]
    original: Callable[..., Any] = getattr(owner, name)

    def slow(*args: Any, **kwargs: Any) -> Any:
        found = original(*args, **kwargs)
        calls[0] += 1
        skew[0] += _SLOW_STEP_SECONDS
        return found

    monkeypatch.setattr(time, "monotonic", lambda: real_clock() + skew[0])
    monkeypatch.setattr(owner, name, slow)
    assert _judge(command, project)[0] == Decision.DENY
    assert calls[0] > 0


#: A nested shell body the evaluation walks into, reaching nothing protected.
_HANDED_BODY = "bash -c 'grep -R foo src'"


def test_passing_the_deadline_denies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _judge(_HANDED_BODY, project)[0] == Decision.ALLOW
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    decision, reason = _judge(_HANDED_BODY, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


def test_passing_the_deadline_denies_a_plain_read_too(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    assert _judge("grep -R foo src", project)[0] == Decision.DENY


def test_the_production_deadline_is_half_a_second_and_passing_it_denies(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert recursive_search.EVALUATION_DEADLINE_SECONDS == 0.5
    readings = iter(range(1_000_000))
    # A clock that moves on 0.3 s at every reading: the third reading is past 0.5 s.
    monkeypatch.setattr(recursive_search.time, "monotonic", lambda: next(readings) * 0.3)
    assert _judge("grep -R foo src/", project)[0] == Decision.DENY
