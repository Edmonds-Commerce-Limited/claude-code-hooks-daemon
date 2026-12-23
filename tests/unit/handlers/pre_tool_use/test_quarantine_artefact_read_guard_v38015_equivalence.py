"""The read guard decides every corpus command as v3.80.15 did, with only the named differences.

Each command runs in a project with and without a protected file, with and without an
index. The differences allowed from v3.80.15's decision are exactly two: a variable the
command sets is judged by its value (a deny where the value names a protected file), and
a glob under a directory nothing pins gains an advisory that the read was not judged.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.read_guard_corpus import (
    CORPUS,
    OTHER_COMMANDS,
    STATES,
    UNKNOWN_DIRECTORY_GLOBS,
    VARIABLE_VALUE_COMMANDS,
    decide,
)
from tests.unit.handlers.pre_tool_use.read_guard_corpus_v38015 import V38015_DECISIONS

_CASES = [(command, artefact, indexed) for command in CORPUS for artefact, indexed in STATES]
_UNPLACED_TEXT = "could not be placed"
_NOT_JUDGED_TEXT = "the read was not judged"


def _is_stricter_by_value(command: str, artefact: bool, indexed: bool) -> bool:
    """Does the variable's value name a protected file the index holds?"""
    return command in VARIABLE_VALUE_COMMANDS and "{plan}" in command and artefact and indexed


def test_the_corpus_measures_every_case() -> None:
    assert set(V38015_DECISIONS) == set(_CASES)


@pytest.mark.parametrize(("command", "artefact", "indexed"), _CASES)
def test_the_decision_equals_v38015s_except_for_a_variable_value_or_an_added_advisory(
    command: str, artefact: bool, indexed: bool
) -> None:
    old_decision, old_advisory = V38015_DECISIONS[(command, artefact, indexed)]
    decision, advisory = decide(command, artefact=artefact, indexed=indexed)
    if _is_stricter_by_value(command, artefact, indexed):
        assert old_decision == "allow"
        assert decision == "deny"
        return
    assert decision == old_decision
    if command in OTHER_COMMANDS:
        assert bool(advisory) == old_advisory
    else:
        assert bool(advisory) >= old_advisory


@pytest.mark.parametrize(("command", "artefact", "indexed"), _CASES)
def test_nothing_v38015_denied_is_allowed(command: str, artefact: bool, indexed: bool) -> None:
    if V38015_DECISIONS[(command, artefact, indexed)][0] == "deny":
        assert decide(command, artefact=artefact, indexed=indexed)[0] == "deny"


@pytest.mark.parametrize(
    ("command", "artefact", "indexed"),
    [case for case in _CASES if case[0] in UNKNOWN_DIRECTORY_GLOBS],
)
def test_every_glob_under_an_unknown_directory_says_it_was_not_judged(
    command: str, artefact: bool, indexed: bool
) -> None:
    decision, advisory = decide(command, artefact=artefact, indexed=indexed)
    assert decision == "allow"
    assert _UNPLACED_TEXT in advisory
    assert _NOT_JUDGED_TEXT in advisory
